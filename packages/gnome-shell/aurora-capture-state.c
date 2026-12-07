// SPDX-License-Identifier: GPL-2.0-only

#include <fcntl.h>
#include <glib-unix.h>
#include <glib.h>
#include <gudev/gudev.h>
#include <pipewire/pipewire.h>
#include <spa/utils/keys.h>
#include <stdio.h>
#include <unistd.h>

enum capture_kind {
	CAMERA = 1,
	MIC_HQ = 2,
	MIC_LQ = 4,
};

struct monitor {
	GMainLoop *main;
	GHashTable *objects;
	GPtrArray *cameras;
	struct pw_registry *registry;
	struct pw_core *core;
	struct pw_context *context;
	struct pw_loop *loop;
	struct spa_hook core_listener;
	struct spa_hook registry_listener;
	guint pipewire_id;
	guint retry_id;
	guint disconnect_id;
	guint publish_id;
	int published;
};

struct object {
	struct monitor *monitor;
	struct pw_proxy *proxy;
	struct spa_hook listener;
	enum capture_kind kind;
	bool recorder;
	bool running;
	bool is_link;
	uint32_t source;
	uint32_t target;
};

struct camera {
	struct monitor *monitor;
	guint watch_id;
	int fd;
	bool active;
};

static gboolean publish(gpointer data)
{
	struct monitor *monitor = data;
	GHashTableIter iter;
	gpointer value;
	unsigned int state = 0;

	monitor->publish_id = 0;
	for (guint i = 0; i < monitor->cameras->len; i++) {
		struct camera *camera = g_ptr_array_index(monitor->cameras, i);

		if (camera->active)
			state |= CAMERA;
	}

	g_hash_table_iter_init(&iter, monitor->objects);
	while (g_hash_table_iter_next(&iter, NULL, &value)) {
		struct object *obj = value;
		struct object *source, *target;

		if (!obj->running)
			continue;
		if (obj->kind == CAMERA)
			state |= CAMERA;
		if (!obj->is_link)
			continue;

		source = g_hash_table_lookup(monitor->objects, GUINT_TO_POINTER(obj->source));
		target = g_hash_table_lookup(monitor->objects, GUINT_TO_POINTER(obj->target));
		if (source && source->running && target && target->running && target->recorder)
			state |= source->kind & (MIC_HQ | MIC_LQ);
	}

	if (monitor->published != (int)state) {
		if (printf("%u\n", state) < 0 || fflush(stdout) == EOF)
			g_main_loop_quit(monitor->main);
		monitor->published = state;
	}
	return G_SOURCE_REMOVE;
}

static void queue_publish(struct monitor *monitor)
{
	if (!monitor->publish_id)
		monitor->publish_id = g_idle_add(publish, monitor);
}

static bool is_audio_source(const char *klass)
{
	return g_strcmp0(klass, "Audio/Source") == 0 ||
	       g_strcmp0(klass, "Audio/Source/Internal") == 0;
}

static void classify_node(struct object *obj, const struct spa_dict *props)
{
	const char *klass = spa_dict_lookup(props, PW_KEY_MEDIA_CLASS);
	const char *name = spa_dict_lookup(props, PW_KEY_NODE_NAME) ?: "";
	const char *api = spa_dict_lookup(props, PW_KEY_DEVICE_API);
	const char *role = spa_dict_lookup(props, PW_KEY_MEDIA_ROLE);
	const char *pcm = spa_dict_lookup(props, SPA_KEY_API_ALSA_PCM_ID);
	const char *driver = spa_dict_lookup(props, "alsa.driver_name") ?: "";
	const char *pcm_name = spa_dict_lookup(props, "alsa.name");

	obj->kind = 0;
	if (g_strcmp0(klass, "Video/Source") == 0 &&
	    (g_strcmp0(api, "v4l2") == 0 || g_strcmp0(api, "libcamera") == 0 ||
	     g_strcmp0(role, "Camera") == 0))
		obj->kind = CAMERA;

	if (is_audio_source(klass)) {
		if (g_str_has_prefix(name, "sgv2.mic.raw.") ||
		    (g_str_has_prefix(name, "alsa_input.platform-") && g_str_has_suffix(name, ".RawMics")) ||
		    g_strcmp0(pcm, "lpai") == 0 || g_strcmp0(pcm, "hpai") == 0 ||
		    (g_str_has_suffix(driver, "_aop_audio") &&
		     g_strcmp0(pcm_name, "Microphone Array") == 0))
			obj->kind = MIC_LQ;
		else if (g_str_has_prefix(name, "sgv2.mic.") ||
			 (g_str_has_prefix(name, "effect_output.") && g_str_has_suffix(name, "-mic")))
			obj->kind = MIC_HQ;
	}

	/* The raw feed into the HQ processing graph is not an app capture. */
	obj->recorder = g_strcmp0(klass, "Stream/Input/Audio") == 0 &&
			!g_str_has_prefix(name, "sgv2.mic.") &&
			!(g_str_has_prefix(name, "audio_effect.") && g_str_has_suffix(name, "-mic"));
}

static void node_info(void *data, const struct pw_node_info *info)
{
	struct object *obj = data;

	if ((info->change_mask & PW_NODE_CHANGE_MASK_PROPS) && info->props)
		classify_node(obj, info->props);
	if (info->change_mask & PW_NODE_CHANGE_MASK_STATE)
		obj->running = info->state == PW_NODE_STATE_RUNNING;
	queue_publish(obj->monitor);
}

static void link_info(void *data, const struct pw_link_info *info)
{
	struct object *obj = data;

	obj->source = info->output_node_id;
	obj->target = info->input_node_id;
	if (info->change_mask & PW_LINK_CHANGE_MASK_STATE)
		obj->running = info->state == PW_LINK_STATE_ACTIVE;
	queue_publish(obj->monitor);
}

static const struct pw_node_events node_events = {
	PW_VERSION_NODE_EVENTS,
	.info = node_info,
};

static const struct pw_link_events link_events = {
	PW_VERSION_LINK_EVENTS,
	.info = link_info,
};

static void object_free(gpointer data)
{
	struct object *obj = data;

	spa_hook_remove(&obj->listener);
	pw_proxy_destroy(obj->proxy);
	g_free(obj);
}

static void registry_global(void *data, uint32_t id, uint32_t permissions,
			    const char *type, uint32_t version, const struct spa_dict *props)
{
	struct monitor *monitor = data;
	struct pw_registry *registry = monitor->registry;
	struct object *obj;
	const char *klass;
	bool is_link = g_str_equal(type, PW_TYPE_INTERFACE_Link);

	(void)permissions;
	if (!is_link) {
		if (!g_str_equal(type, PW_TYPE_INTERFACE_Node) || !props)
			return;
		klass = spa_dict_lookup(props, PW_KEY_MEDIA_CLASS);
		if (!is_audio_source(klass) && g_strcmp0(klass, "Video/Source") != 0 &&
		    g_strcmp0(klass, "Stream/Input/Audio") != 0)
			return;
	}

	obj = g_new0(struct object, 1);
	obj->monitor = monitor;
	if (!is_link)
		classify_node(obj, props);
	obj->is_link = is_link;
	obj->proxy = pw_registry_bind(registry, id, type,
				      MIN(version, is_link ? PW_VERSION_LINK : PW_VERSION_NODE), 0);
	if (!obj->proxy) {
		g_free(obj);
		return;
	}
	if (is_link)
		pw_link_add_listener((struct pw_link *)obj->proxy, &obj->listener, &link_events, obj);
	else
		pw_node_add_listener((struct pw_node *)obj->proxy, &obj->listener, &node_events, obj);
	g_hash_table_insert(monitor->objects, GUINT_TO_POINTER(id), obj);
}

static void registry_remove(void *data, uint32_t id)
{
	struct monitor *monitor = data;

	if (g_hash_table_remove(monitor->objects, GUINT_TO_POINTER(id)))
		queue_publish(monitor);
}

static const struct pw_registry_events registry_events = {
	PW_VERSION_REGISTRY_EVENTS,
	.global = registry_global,
	.global_remove = registry_remove,
};

static gboolean camera_ready(int fd, GIOCondition condition, gpointer data)
{
	struct camera *camera = data;
	char value;
	bool gone = (condition & (G_IO_HUP | G_IO_NVAL)) ||
		    pread(fd, &value, 1, 0) != 1;

	camera->active = !gone && value == '1';
	queue_publish(camera->monitor);
	if (gone)
		camera->watch_id = 0;
	return gone ? G_SOURCE_REMOVE : G_SOURCE_CONTINUE;
}

static void camera_free(gpointer data)
{
	struct camera *camera = data;

	if (camera->watch_id)
		g_source_remove(camera->watch_id);
	close(camera->fd);
	g_free(camera);
}

static void scan_cameras(struct monitor *monitor)
{
	const char *dir = "/sys/bus/platform/drivers/apple-isp";
	g_autoptr(GDir) devices = g_dir_open(dir, 0, NULL);
	const char *name;

	g_ptr_array_set_size(monitor->cameras, 0);
	while (devices && (name = g_dir_read_name(devices))) {
		g_autofree char *path = g_build_filename(dir, name, "capture_active", NULL);
		struct camera *camera;
		int fd = open(path, O_RDONLY | O_CLOEXEC);

		if (fd < 0)
			continue;
		camera = g_new0(struct camera, 1);
		camera->fd = fd;
		camera->monitor = monitor;
		camera_ready(fd, 0, camera);
		camera->watch_id = g_unix_fd_add(fd, G_IO_PRI, camera_ready, camera);
		g_ptr_array_add(monitor->cameras, camera);
	}
	queue_publish(monitor);
}

static void uevent(GUdevClient *client, const char *action, GUdevDevice *device, gpointer data)
{
	(void)client;
	(void)action;
	(void)device;
	scan_cameras(data);
}

static void disconnect_pipewire(struct monitor *monitor)
{
	if (monitor->pipewire_id)
		g_clear_handle_id(&monitor->pipewire_id, g_source_remove);
	g_hash_table_remove_all(monitor->objects);
	if (monitor->registry) {
		spa_hook_remove(&monitor->registry_listener);
		pw_proxy_destroy((struct pw_proxy *)monitor->registry);
		monitor->registry = NULL;
	}
	if (monitor->core) {
		spa_hook_remove(&monitor->core_listener);
		pw_core_disconnect(monitor->core);
		monitor->core = NULL;
	}
	if (monitor->context) {
		pw_context_destroy(monitor->context);
		monitor->context = NULL;
	}
	if (monitor->loop) {
		pw_loop_leave(monitor->loop);
		pw_loop_destroy(monitor->loop);
		monitor->loop = NULL;
	}
}

static gboolean connect_pipewire(gpointer data);

static gboolean reconnect_pipewire(gpointer data)
{
	struct monitor *monitor = data;

	monitor->disconnect_id = 0;
	disconnect_pipewire(monitor);
	queue_publish(monitor);
	monitor->retry_id = g_timeout_add_seconds(2, connect_pipewire, monitor);
	return G_SOURCE_REMOVE;
}

static void queue_reconnect(struct monitor *monitor)
{
	if (!monitor->disconnect_id)
		monitor->disconnect_id = g_idle_add(reconnect_pipewire, monitor);
}

static gboolean pipewire_ready(int fd, GIOCondition condition, gpointer data)
{
	struct monitor *monitor = data;

	(void)fd;
	if ((condition & (G_IO_ERR | G_IO_HUP | G_IO_NVAL)) ||
	    pw_loop_iterate(monitor->loop, 0) < 0) {
		monitor->pipewire_id = 0;
		queue_reconnect(monitor);
		return G_SOURCE_REMOVE;
	}
	return G_SOURCE_CONTINUE;
}

static void core_error(void *data, uint32_t id, int seq, int res, const char *message)
{
	(void)seq;
	(void)message;
	if (id == PW_ID_CORE && res == -EPIPE)
		queue_reconnect(data);
}

static const struct pw_core_events core_events = {
	PW_VERSION_CORE_EVENTS,
	.error = core_error,
};

static gboolean connect_pipewire(gpointer data)
{
	struct monitor *monitor = data;

	monitor->loop = pw_loop_new(NULL);
	if (!monitor->loop)
		return G_SOURCE_CONTINUE;

	pw_loop_enter(monitor->loop);
	monitor->context = pw_context_new(monitor->loop, NULL, 0);
	if (!monitor->context)
		goto failed;
	monitor->core = pw_context_connect(monitor->context, NULL, 0);
	if (!monitor->core)
		goto failed;
	pw_core_add_listener(monitor->core, &monitor->core_listener, &core_events, monitor);
	monitor->registry = pw_core_get_registry(monitor->core, PW_VERSION_REGISTRY, 0);
	if (!monitor->registry)
		goto failed;

	pw_registry_add_listener(monitor->registry, &monitor->registry_listener,
				 &registry_events, monitor);
	monitor->pipewire_id = g_unix_fd_add(pw_loop_get_fd(monitor->loop), G_IO_IN,
					    pipewire_ready, monitor);
	monitor->retry_id = 0;
	return G_SOURCE_REMOVE;

failed:
	disconnect_pipewire(monitor);
	return G_SOURCE_CONTINUE;
}

int main(int argc, char **argv)
{
	const char *subsystems[] = { "video4linux", NULL };
	struct monitor monitor = { .published = -1 };
	g_autoptr(GUdevClient) udev = g_udev_client_new(subsystems);

	pw_init(&argc, &argv);
	monitor.main = g_main_loop_new(NULL, FALSE);
	monitor.objects = g_hash_table_new_full(g_direct_hash, g_direct_equal, NULL, object_free);
	monitor.cameras = g_ptr_array_new_with_free_func(camera_free);
	g_signal_connect(udev, "uevent", G_CALLBACK(uevent), &monitor);
	scan_cameras(&monitor);

	if (connect_pipewire(&monitor) == G_SOURCE_CONTINUE)
		monitor.retry_id = g_timeout_add_seconds(2, connect_pipewire, &monitor);
	g_main_loop_run(monitor.main);
	g_clear_handle_id(&monitor.publish_id, g_source_remove);
	g_clear_handle_id(&monitor.retry_id, g_source_remove);
	g_clear_handle_id(&monitor.disconnect_id, g_source_remove);
	disconnect_pipewire(&monitor);
	g_hash_table_unref(monitor.objects);
	g_ptr_array_unref(monitor.cameras);
	g_main_loop_unref(monitor.main);
	pw_deinit();
	return 0;
}
