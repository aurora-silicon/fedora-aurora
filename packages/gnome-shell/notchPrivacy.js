// SPDX-License-Identifier: GPL-2.0-only

import Cairo from 'cairo';
import Clutter from 'gi://Clutter';
import Gio from 'gi://Gio';
import GLib from 'gi://GLib';
import St from 'gi://St';

const CAMERA = 1;
const MIC_HQ = 2;
const MIC_LQ = 4;
const GREEN = [0x5f / 255, 0xc4 / 255, 0x81 / 255];
const RED = [0xcf / 255, 0x56 / 255, 0x65 / 255];
const ORANGE = [0xd9 / 255, 0x88 / 255, 0x47 / 255];
const LINE_WIDTH = 1.5;
const GLOW_RADIUS = 5;
const COLOUR_BLEND_WIDTH = 0.09;
const FADE_IN = 250;
const FADE_OUT = 400;
const INSET = GLOW_RADIUS + 2 * LINE_WIDTH;
const DECODER = new TextDecoder();

// Panel descriptions for kernels that predate the DRM geometry attributes.
const BEZEL_CAMERA_PANELS = new Set([
    'apple,panel-j293',
    'apple,panel-j313',
    'apple,panel-j493',
    'apple,panel-j700',
]);

// PROLED panel modes for the saved-kernel fallback.
const PROLED_PANELS = new Map([
    ['apple,panel-k114', [3024, 1986]],
    ['apple,panel-k116', [3472, 2266]],
]);

// The 14-inch and 16-inch MacBook Pro dimensional drawings (sheet 1, detail A)
// put the centred 11.77 × 6.38 mm camera and sensor keep-out 1.60 mm below
// the active screen edge. Convert at 254 ppi and verify the outline optically.
const PROLED_KEEPOUT = {width: 118, y: 16, height: 64, radius: 32};

export function readSavedPanelGeometry(root = Gio.File.new_for_path('/sys/firmware/devicetree/base')) {
    try {
        const [, alias] = root.resolve_relative_path('aliases/dcp').load_contents(null);
        const dcpPath = DECODER.decode(alias).split('\0')[0];
        if (!dcpPath.startsWith('/') || dcpPath.split('/').includes('..'))
            return null;

        const dcp = root.resolve_relative_path(dcpPath.slice(1));
        const [, bytes] = dcp.resolve_relative_path('panel/compatible').load_contents(null);
        const compatible = DECODER.decode(bytes).split('\0');
        const notchHeight = dcp.get_child('apple,notch-height');
        if (compatible.some(name => BEZEL_CAMERA_PANELS.has(name)))
            return notchHeight.query_exists(null) ? null : {edge: true};

        const [, rows] = notchHeight.load_contents(null);
        if (rows.length !== 4)
            return null;
        const notchRows = new DataView(rows.buffer, rows.byteOffset, rows.byteLength).getUint32(0);
        if (!notchRows)
            return null;

        const proled = compatible.find(name => PROLED_PANELS.has(name));
        if (!proled)
            return {notchRows};

        const [panelWidth, panelHeight] = PROLED_PANELS.get(proled);
        const {width, y, height, radius} = PROLED_KEEPOUT;
        if (notchRows < y + height || notchRows >= panelHeight)
            return null;
        return {panelWidth, panelHeight, x: (panelWidth - width) / 2, y, width, height,
            topRadius: radius, bottomRadius: radius, notchRows};
    } catch (e) {
        if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            logError(e);
    }
    return null;
}

function savedConnectorGeometry(panel, directory) {
    if (panel.edge || panel.panelWidth)
        return panel;

    // With reserved rows alone, position the bar below the camera band. Both
    // modes have a 16:10 usable desktop. DRM lists the preferred native mode
    // before larger scaled modes, whose rows are not physical panel rows.
    const [, bytes] = directory.get_child('modes').load_contents(null);
    for (const [, width, height] of DECODER.decode(bytes).matchAll(/^(\d+)x(\d+)$/gm)) {
        const panelWidth = Number(width);
        const usableHeight = Math.round(panelWidth * 10 / 16);
        const panelHeight = usableHeight + panel.notchRows;
        if (Number(height) === panelHeight || Number(height) === usableHeight)
            return {panelWidth, panelHeight, notchRows: panel.notchRows, bandOnly: true};
    }
    return null;
}

function kernelOwnsIndicator(directory) {
    try {
        const [, bytes] = directory.get_child('capture_privacy_indicator').load_contents(null);
        return DECODER.decode(bytes).trim() === 'kernel';
    } catch (e) {
        if (!e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND))
            logError(e);
        return false;
    }
}

export function readCutouts(drm = Gio.File.new_for_path('/sys/class/drm'),
    savedGeometry = readSavedPanelGeometry()) {
    const cutouts = new Map();
    const seen = new Set();
    let connectors;
    try {
        connectors = drm.enumerate_children('standard::name', Gio.FileQueryInfoFlags.NONE, null);
        for (let info; (info = connectors.next_file(null)); ) {
            const name = info.get_name();
            const connector = /^card[0-9]+-(eDP-[0-9]+)$/.exec(name);
            if (!connector)
                continue;
            const id = connector[1];
            const directory = drm.get_child(name);
            const duplicate = seen.has(id);
            seen.add(id);

            // Mutter cannot identify which DRM device owns a duplicate name.
            if (kernelOwnsIndicator(directory)) {
                cutouts.set(id, duplicate ? null : {kernelOwned: true});
                continue;
            }
            if (cutouts.get(id)?.kernelOwned) {
                cutouts.set(id, null);
                continue;
            }

            try {
                if (directory.get_child('camera_above_active_area').query_exists(null)) {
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
                cutouts.set(id, cutouts.has(id) ? null : {
                    panelWidth, panelHeight, x, y, width, height, topRadius, bottomRadius, notchRows,
                });
            } catch (e) {
                if (e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.NOT_FOUND)) {
                    if (savedGeometry) {
                        const geometry = savedConnectorGeometry(savedGeometry, directory);
                        if (geometry)
                            cutouts.set(id, cutouts.has(id) ? null : geometry);
                    }
                } else {
                    logError(e);
                }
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

function projectBar(monitorWidth, y = 0) {
    const width = monitorWidth * 0.14;
    return {bar: true, x: (monitorWidth - width) / 2, y, width, height: LINE_WIDTH};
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
    if (cutout.bandOnly)
        return projectBar(monitorWidth, cutout.notchRows * scale);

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

function straight(x, y, endX, endY) {
    const length = Math.hypot(endX - x, endY - y);
    return {length, x, y, dx: (endX - x) / length, dy: (endY - y) / length};
}

function quarterArc(x, y, radius, start) {
    return {length: radius * Math.PI / 2, x, y, radius, start};
}

// The left half runs from the top edge (Notch) or the top centre
// (Cutout, PROLED) to the bottom centre. The right half is its reflection.
export function outlineHalf(shape) {
    const left = shape.x - LINE_WIDTH;
    const middle = shape.x + shape.width / 2;
    const top = shape.y - LINE_WIDTH;
    const bottom = shape.y + shape.height + LINE_WIDTH;
    const topRadius = shape.topRadius + LINE_WIDTH;
    const bottomRadius = shape.bottomRadius + LINE_WIDTH;
    const pieces = [];

    if (!shape.attached) {
        pieces.push(straight(middle, top, left + topRadius, top));
        pieces.push(quarterArc(left + topRadius, top + topRadius, topRadius, -Math.PI / 2));
    }
    pieces.push(straight(left, shape.attached ? 0 : top + topRadius, left, bottom - bottomRadius));
    pieces.push(quarterArc(left + bottomRadius, bottom - bottomRadius, bottomRadius, Math.PI));
    pieces.push(straight(left + bottomRadius, bottom, middle, bottom));
    return pieces.filter(piece => piece.length > 1e-7);
}

function mixColour(first, last, weight) {
    if (first === last || weight <= 0)
        return first;
    if (weight >= 1)
        return last;
    return first.map((value, i) => value * (1 - weight) + last[i] * weight);
}

function colourStops(state, length, closed) {
    const colours = [];
    if (state & MIC_HQ)
        colours.push(RED);
    if (state & MIC_LQ)
        colours.push(ORANGE);
    if (state & CAMERA)
        colours.push(GREEN);
    if (!colours.length)
        return [];

    const first = colours[0];
    const last = colours[colours.length - 1];
    // Share the blend length between the colour joins, including the wrap.
    const joins = Math.max(1, colours.length - (closed ? 0 : 1));
    const halfBlend = length * COLOUR_BLEND_WIDTH / (2 * joins);
    const join = closed && colours.length > 1 ? mixColour(last, first, 0.5) : null;
    const stops = [{position: 0, colour: join ?? first}];
    if (join)
        stops.push({position: halfBlend, colour: first});
    for (let i = 1; i < colours.length; i++) {
        const split = length * i / colours.length;
        stops.push({position: split - halfBlend, colour: colours[i - 1]},
            {position: split + halfBlend, colour: colours[i]});
    }
    if (join)
        stops.push({position: length - halfBlend, colour: last});
    stops.push({position: length, colour: join ?? last});
    return stops;
}

export function outlineSections(shape, state) {
    const pieces = outlineHalf(shape);
    const half = pieces.reduce((sum, piece) => sum + piece.length, 0);
    const length = 2 * half;
    const stops = colourStops(state, length, !shape.attached);
    const sections = [];

    for (let i = 1; i < stops.length; i++) {
        const start = stops[i - 1];
        const end = stops[i];
        const colour = position =>
            mixColour(start.colour, end.colour, (position - start.position) /
                (end.position - start.position));
        if (start.position < half) {
            const to = Math.min(end.position, half);
            sections.push({from: start.position, to, colour: start.colour,
                endColour: colour(to), right: false});
        }
        if (end.position > half) {
            const from = Math.max(start.position, half);
            sections.push({from: length - end.position, to: length - from,
                colour: end.colour, endColour: colour(from), right: true});
        }
    }
    return {pieces, sections};
}

function traceSection(cr, pieces, from, to) {
    let position = 0;
    let started = false;

    for (const piece of pieces) {
        const a = Math.max(0, from - position);
        const b = Math.min(piece.length, to - position);
        position += piece.length;
        if (a >= b)
            continue;

        if (piece.radius) {
            cr.arcNegative(piece.x, piece.y, piece.radius,
                piece.start - a / piece.radius, piece.start - b / piece.radius);
        } else {
            if (!started)
                cr.moveTo(piece.x + a * piece.dx, piece.y + a * piece.dy);
            cr.lineTo(piece.x + b * piece.dx, piece.y + b * piece.dy);
        }
        started = true;
    }
}

function outlinePoint(pieces, position) {
    for (const piece of pieces) {
        if (position <= piece.length || piece === pieces[pieces.length - 1]) {
            if (piece.radius) {
                const angle = piece.start - position / piece.radius;
                return [piece.x + Math.cos(angle) * piece.radius,
                    piece.y + Math.sin(angle) * piece.radius];
            }
            return [piece.x + position * piece.dx, piece.y + position * piece.dy];
        }
        position -= piece.length;
    }
    return [0, 0];
}

function drawSection(cr, pieces, {colour, endColour, from, to}) {
    const endpoints = colour === endColour ? null :
        [...outlinePoint(pieces, from), ...outlinePoint(pieces, to)];
    const source = alpha => {
        if (!endpoints) {
            cr.setSourceRGBA(...colour, alpha);
            return;
        }
        const gradient = new Cairo.LinearGradient(...endpoints);
        gradient.addColorStopRGBA(0, ...colour, alpha);
        gradient.addColorStopRGBA(1, ...endColour, alpha);
        cr.setSource(gradient);
    };

    // Approximate a Gaussian blur in the cached drawing-area texture.
    for (let blur = GLOW_RADIUS; blur >= 1; blur--) {
        traceSection(cr, pieces, from, to);
        cr.setLineWidth(LINE_WIDTH + 2 * blur);
        source(0.13 * Math.exp(-(blur ** 2) / 14));
        cr.stroke();
    }
    traceSection(cr, pieces, from, to);
    cr.setLineWidth(LINE_WIDTH);
    source(0.98);
    cr.stroke();
}

function paintBar(cr, shape, state) {
    const stops = colourStops(state, shape.width, false);
    const y = shape.y + LINE_WIDTH;
    const fill = (width, alpha) => {
        const gradient = new Cairo.LinearGradient(shape.x, 0, shape.x + shape.width, 0);
        for (const {position, colour} of stops)
            gradient.addColorStopRGBA(position / shape.width, ...colour, alpha);
        cr.rectangle(shape.x, y - width / 2, shape.width, width);
        cr.setSource(gradient);
        cr.fill();
    };

    cr.pushGroup();
    for (let blur = GLOW_RADIUS; blur >= 1; blur--)
        fill(LINE_WIDTH + 2 * blur, 0.13 * Math.exp(-(blur ** 2) / 14));
    fill(LINE_WIDTH, 0.98);
    cr.popGroupToSource();
    const taper = new Cairo.LinearGradient(shape.x, 0, shape.x + shape.width, 0);
    taper.addColorStopRGBA(0, 0, 0, 0, 0);
    taper.addColorStopRGBA(0.18, 0, 0, 0, 1);
    taper.addColorStopRGBA(0.82, 0, 0, 0, 1);
    taper.addColorStopRGBA(1, 0, 0, 0, 0);
    cr.mask(taper);
}

export function paintOutline(cr, shape, state) {
    if (!state)
        return;
    if (shape.bar) {
        paintBar(cr, shape, state);
        return;
    }

    const {pieces, sections} = outlineSections(shape, state);
    for (const section of sections) {
        cr.save();
        if (section.right) {
            cr.translate(2 * shape.x + shape.width, 0);
            cr.scale(-1, 1);
        }
        drawSection(cr, pieces, section);
        cr.restore();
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
            if (!cutout || cutout.kernelOwned)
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
            this._layout.addTopChrome(actor);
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
                paintOutline(cr, shape, state);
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
