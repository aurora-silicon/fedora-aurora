// SPDX-License-Identifier: GPL-2.0-only

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

const CAMERA = 1;
const MIC_HQ = 2;
const MIC_LQ = 4;
const GREEN = [0.20, 0.94, 0.40];
const RED = [1.00, 0.23, 0.30];
const ORANGE = [1.00, 0.55, 0.15];
const LINE_WIDTH = 1.5;
const GLOW_RADIUS = 5;
const FADE_IN = 250;
const FADE_OUT = 400;
const INSET = GLOW_RADIUS + 2 * LINE_WIDTH;
const DECODER = new TextDecoder();

function readCutouts() {
    const cutouts = new Map();
    const drm = Gio.File.new_for_path('/sys/class/drm');
    let connectors;
    try {
        connectors = drm.enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
        for (let info; (info = connectors.next_file(null)); ) {
            const name = info.get_name();
            const connector = /^card[0-9]+-(eDP-[0-9]+)$/.exec(name);
            if (!connector)
                continue;

            try {
                const directory = drm.get_child(name);
                if (directory.get_child('camera_above_active_area').query_exists(null)) {
                    const id = connector[1];
                    cutouts.set(id, cutouts.has(id) ? null : {edge: true});
                    continue;
                }
                const [, bytes] = directory.get_child('cutout_geometry').load_contents(null);
                const items = DECODER.decode(bytes).trim().split(/\s+/);
                if (items.length !== 9 || items.some(item => !/^\d+$/.test(item)))
                    continue;
                const [panelWidth, panelHeight, x, y, width, height,
                    topRadius, bottomRadius, notchRows] = items.map(Number);

                if (!panelWidth || !panelHeight || !width || !height || !notchRows ||
                    x + width > panelWidth || y + height > notchRows || notchRows >= panelHeight ||
                    2 * Math.max(topRadius, bottomRadius) > width || topRadius + bottomRadius > height)
                    continue;
                // A duplicate connector name is ambiguous across DRM devices.
                const id = connector[1];
                cutouts.set(id, cutouts.has(id) ? null : {
                    panelWidth, panelHeight, x, y, width, height, topRadius, bottomRadius, notchRows,
                });
            } catch (e) {
                if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
                    logError(e);
            }
        }
    } catch (e) {
        if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            logError(e);
    } finally {
        connectors?.close(null);
    }
    return cutouts;
}

function projectBar(monitorWidth) {
    const width = monitorWidth * 0.14;
    return {bar: true, x: (monitorWidth - width) / 2, y: 0, width, height: LINE_WIDTH};
}

export function projectCutout(cutout, monitorWidth, monitorHeight) {
    if (cutout.edge)
        return projectBar(monitorWidth);
    const scale = monitorWidth / cutout.panelWidth;
    const fullHeight = cutout.panelHeight * scale;
    const hiddenHeight = (cutout.panelHeight - cutout.notchRows) * scale;
    const hidden = Math.abs(monitorHeight - hiddenHeight) < Math.abs(monitorHeight - fullHeight);
    // Width and height rounding can each move the expected edge by one pixel.
    if (Math.abs(monitorHeight - (hidden ? hiddenHeight : fullHeight)) > 2)
        return null;

    if (hidden)
        return projectBar(monitorWidth);

    return {
        x: cutout.x * scale,
        y: cutout.y * scale,
        width: cutout.width * scale,
        height: cutout.height * scale,
        topRadius: cutout.topRadius * scale,
        bottomRadius: cutout.bottomRadius * scale,
        attached: cutout.y === 0,
    };
}

function outline(cr, shape) {
    const offset = LINE_WIDTH;
    const x0 = shape.x - offset;
    const x1 = shape.x + shape.width + offset;
    const y0 = shape.y - offset;
    const y1 = shape.y + shape.height + offset;
    const r1 = shape.bottomRadius + offset;

    if (shape.attached)
        cr.moveTo(x0, y0);
    else
        cr.moveTo(x0, y0 + shape.topRadius + offset);
    cr.lineTo(x0, y1 - r1);
    cr.arcNegative(x0 + r1, y1 - r1, r1, Math.PI, Math.PI / 2);
    cr.lineTo(x1 - r1, y1);
    cr.arcNegative(x1 - r1, y1 - r1, r1, Math.PI / 2, 0);

    if (shape.attached) {
        cr.lineTo(x1, y0);
        return;
    }

    const r0 = shape.topRadius + offset;
    cr.lineTo(x1, y0 + r0);
    cr.arcNegative(x1 - r0, y0 + r0, r0, 0, -Math.PI / 2);
    cr.lineTo(x0 + r0, y0);
    cr.arcNegative(x0 + r0, y0 + r0, r0, -Math.PI / 2, -Math.PI);
    cr.closePath();
}

function drawOutline(cr, shape, colour) {
    // Approximate a Gaussian blur in the cached drawing-area texture.
    for (let blur = GLOW_RADIUS; blur >= 1; blur--) {
        outline(cr, shape);
        cr.setLineWidth(LINE_WIDTH + 2 * blur);
        cr.setSourceRGBA(...colour, 0.13 * Math.exp(-(blur ** 2) / 14));
        cr.stroke();
    }
    outline(cr, shape);
    cr.setLineWidth(LINE_WIDTH);
    cr.setSourceRGBA(...colour, 0.98);
    cr.stroke();
}

function paintBar(cr, shape, state) {
    const camera = state & CAMERA;
    const hq = state & MIC_HQ;
    const lq = state & MIC_LQ;
    const colours = [];
    if (hq)
        colours.push(RED);
    if (lq)
        colours.push(ORANGE);
    if (camera)
        colours.push(GREEN);

    const step = shape.width / colours.length;
    const y = shape.y + LINE_WIDTH;
    cr.pushGroup();
    for (let i = 0; i < colours.length; i++) {
        const x = shape.x + i * step;
        const colour = colours[i];
        for (let blur = GLOW_RADIUS; blur >= 1; blur--) {
            const line = LINE_WIDTH + 2 * blur;
            cr.rectangle(x, y - line / 2, step, line);
            cr.setSourceRGBA(...colour, 0.13 * Math.exp(-(blur ** 2) / 14));
            cr.fill();
        }
        cr.rectangle(x, y - LINE_WIDTH / 2, step, LINE_WIDTH);
        cr.setSourceRGBA(...colour, 0.98);
        cr.fill();
    }

    cr.popGroupToSource();
    const taper = new Cairo.LinearGradient(shape.x, 0, shape.x + shape.width, 0);
    taper.addColorStopRGBA(0, 0, 0, 0, 0);
    taper.addColorStopRGBA(0.18, 0, 0, 0, 1);
    taper.addColorStopRGBA(0.82, 0, 0, 0, 1);
    taper.addColorStopRGBA(1, 0, 0, 0, 0);
    cr.mask(taper);
}

function paintSegment(cr, shape, colour, left, top, right, bottom) {
    cr.save();
    cr.rectangle(left, top, right - left, bottom - top);
    cr.clip();
    drawOutline(cr, shape, colour);
    cr.restore();
}

export function paintOutline(cr, width, height, shape, state) {
    if (!state)
        return;
    if (shape.bar) {
        paintBar(cr, shape, state);
        return;
    }

    const camera = state & CAMERA;
    const hq = state & MIC_HQ;
    const lq = state & MIC_LQ;
    const middle = shape.x + shape.width / 2;

    if (camera && hq && lq) {
        const corner = shape.x + Math.max(shape.bottomRadius, shape.topRadius);
        const midY = shape.y + shape.height / 2;
        paintSegment(cr, shape, RED, 0, 0, corner, height);
        paintSegment(cr, shape, RED, corner, 0, middle, midY);
        paintSegment(cr, shape, ORANGE, corner, midY, middle, height);
        paintSegment(cr, shape, GREEN, middle, 0, width, height);
    } else if ((camera && (hq || lq)) || (hq && lq)) {
        paintSegment(cr, shape, hq ? RED : ORANGE, 0, 0, middle, height);
        paintSegment(cr, shape, camera ? GREEN : ORANGE, middle, 0, width, height);
    } else {
        drawOutline(cr, shape, camera ? GREEN : hq ? RED : ORANGE);
    }
}

class NotchPrivacy {
    constructor(layout) {
        this._layout = layout;
        this._state = 0;
        this._generation = 0;
        this._layout.connect('monitors-changed', () => this._syncMonitor());
        this._syncMonitor();
    }

    _syncMonitor() {
        this._actor?.destroy();
        this._actor = null;
        this._layer = null;
        const manager = global.backend.get_monitor_manager();
        const cutouts = readCutouts();
        for (const logical of manager.get_logical_monitors() ?? []) {
            const monitors = logical.get_monitors();
            // A cloned viewport would put the outline on the external display as well.
            if (monitors.length !== 1 || !monitors[0].is_builtin())
                continue;
            const cutout = cutouts.get(monitors[0].get_connector());
            if (!cutout)
                continue;

            const monitor = global.display.get_monitor_geometry(logical.get_number());
            const shape = projectCutout(cutout, monitor.width, monitor.height);
            if (!shape)
                continue;

            const left = Math.max(0, Math.floor(shape.x - INSET));
            const top = Math.max(0, Math.floor(shape.y - INSET));
            const right = Math.min(monitor.width, Math.ceil(shape.x + shape.width + INSET));
            const bottom = Math.min(monitor.height, Math.ceil(shape.y + shape.height + INSET));
            shape.x -= left;
            shape.y -= top;

            const actor = new St.Widget({reactive: false});
            actor.set_position(monitor.x + left, monitor.y + top);
            actor.set_size(right - left, bottom - top);
            this._layout.addTopChrome(actor, {
                affectsInputRegion: false, affectsStruts: false, trackFullscreen: false,
            });
            this._actor = actor;
            this._shape = shape;
            this._update();
            if (!this._process && !this._retry)
                this._watch();
            return;
        }

        this._generation++;
        this._process?.force_exit();
        this._process = null;
        if (this._retry) {
            GLib.source_remove(this._retry);
            this._retry = 0;
        }
        this._state = 0;
    }

    _update() {
        const actor = this._actor;
        if (!actor)
            return;

        const previous = this._layer;
        const state = this._state;
        this._layer = null;

        if (state) {
            const shape = this._shape;
            const layer = new St.DrawingArea({reactive: false, opacity: 0});
            layer.set_size(...actor.get_size());
            layer.connect('repaint', () => {
                const cr = layer.get_context();
                const [width, height] = layer.get_surface_size();
                paintOutline(cr, width, height, shape, state);
                cr.$dispose();
            });
            actor.add_child(layer);
            this._layer = layer;
            layer.ease({opacity: 255, duration: FADE_IN, mode: Clutter.AnimationMode.EASE_OUT_QUAD});
        }
        if (previous) {
            previous.ease({
                opacity: 0,
                duration: state ? FADE_IN : FADE_OUT,
                mode: Clutter.AnimationMode.EASE_OUT_QUAD,
                onComplete: () => previous.destroy(),
            });
        }
    }

    async _watch() {
        const generation = ++this._generation;
        let stream;
        try {
            const flags = Gio.SubprocessFlags.STDOUT_PIPE;
            this._process = Gio.Subprocess.new(['/usr/libexec/aurora-capture-state'], flags);
            stream = new Gio.DataInputStream({base_stream: this._process.get_stdout_pipe()});
            for (;;) {
                const [line] = await stream.read_line_async(GLib.PRIORITY_DEFAULT, null);
                if (generation !== this._generation || line === null)
                    break;
                const state = DECODER.decode(line);
                if (/^[0-7]$/.test(state) && Number(state) !== this._state) {
                    this._state = Number(state);
                    this._update();
                }
            }
        } catch (e) {
            logError(e, 'Could not monitor capture activity');
        } finally {
            stream?.close(null);
            if (generation === this._generation) {
                this._process?.force_exit();
                this._process = null;
                this._state = 0;
                this._update();
                this._retry = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, 3, () => {
                    this._retry = 0;
                    this._watch();
                    return GLib.SOURCE_REMOVE;
                });
            }
        }
    }
}

export function start(layout) {
    Gio._promisify(Gio.DataInputStream.prototype, 'read_line_async', 'read_line_finish');
    new NotchPrivacy(layout);
}
