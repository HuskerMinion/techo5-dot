// Echo Plus 2nd Gen (L9D29R, lidar) Pogo Plug, held by two of the base screws
//
// For an Echo with the rubber foot removed. The bar screws down across the pad window.
// Three holes: TM4 (D+), TM5 (D-), TM37 (GND). No hole over TM33, which carries about 17 V.
// The screws are unevenly spaced about the window, so the bar only fits one way around.
// Prints engraved face down with no supports.

/* [Output] */
part = "plug";  // ["plug", "test"]

$fn = 96;

// --- Screws ---
screw_span   = 48.16;   // Lower pair, center to center (measured)
screw_near   = 11.81;   // Near screw to the center of the pad window
near_angle   = 7.0;     // Near screw, from the window's short axis toward the Echo's center (photos)
line_angle   = 3.7;     // Screw line, against the same axis (photos)
screw_clear  = 3.3;     // Hole for the 2.9 mm thread
screw_slot   = 0.8;     // Extra travel in the far hole, along the screw line
head_bore    = 6.4;     // Counterbore for the 5.75 mm head
screw_floor  = 2.0;     // Plastic under each head

// --- Pad window ---
pocket_w     = 10.00;   // Toward the rim
pocket_d     = 7.00;
pocket_depth = 2.00;    // Base surface to the window floor
pad_depth    = 2.88;    // Base surface to the pads, rubber base removed (measured)
pad_pitch    = 3.00;

// --- Plug ---
pocket_clear = 0.30;
plug_gap     = 0.20;
nose_r       = 1.50;
tip_chamfer  = 0.40;

// --- Bar ---
bar_h        = 8.00;    // Holds the pin barrels straight
mid_w        = 16.00;   // Around the plug, toward the rim
mid_d        = 17.00;
end_r        = 5.00;
nub_at       = 6.00;    // Small bump beside the window, toward the Echo's center
nub_relief   = [2.4, 4.0, 1.5];

// --- Pogo pins (P100-J) ---
pin_hole_dia  = 1.68;
entry_chamfer = 0.60;
pin_preload   = 1.20;

// --- Pads, [column, row] ---
pad_dp  = [0,  1];      // TM4
pad_dm  = [1,  1];      // TM5
pad_gnd = [0, -1];      // TM37
pad_17v = [1, -1];      // TM33, about 17 V: never a hole here
pads    = [pad_dp, pad_dm, pad_gnd];

function pos(p) = [-p[0] * pad_pitch, p[1] * pad_pitch / 2];
for (p = pads) assert(p != pad_17v, "A pin hole is over the 17 V pad");

// --- Derived. +x points to the Echo's center ---
near       = screw_near * [sin(near_angle), cos(near_angle)];
along      = [-sin(line_angle), cos(line_angle)];
far        = near - screw_span * along;
protrusion = pad_depth + pin_preload;
h          = part == "test" ? 1.6 : bar_h;

echo(near_screw = near, far_screw = far, far_screw_to_window = norm(far),
     pin_tip_past_underside = protrusion);

module rrect(w, d, r) {
    offset(r = r) square([w - 2 * r, d - 2 * r], center = true);
}

module bar_outline() {
    hull() {
        rrect(mid_w, mid_d, 4);
        translate(near) circle(r = end_r);
    }
    hull() {
        rrect(mid_w, mid_d, 4);
        translate(far) circle(r = end_r);
    }
}

module nose() {
    nw = pocket_w - pocket_clear;
    nd = pocket_d - pocket_clear;
    nh = pocket_depth - plug_gap;
    linear_extrude(nh - tip_chamfer) rrect(nw, nd, nose_r);
    hull() {
        translate([0, 0, nh - tip_chamfer]) linear_extrude(0.01) rrect(nw, nd, nose_r);
        translate([0, 0, nh - 0.01])
            linear_extrude(0.01) rrect(nw - 2 * tip_chamfer, nd - 2 * tip_chamfer, nose_r - tip_chamfer);
    }
}

module label(t, x, y) {
    translate([-x, y, -0.01]) linear_extrude(0.6) mirror([1, 0, 0])
        text(t, size = 2.0, font = "Liberation Sans:style=Bold", halign = "center", valign = "center");
}

difference() {
    union() {
        linear_extrude(h) bar_outline();
        translate([0, 0, h - 0.01]) nose();
    }

    for (p = pads)
        translate(pos(p)) {
            translate([0, 0, -0.5]) cylinder(h = h + pocket_depth + 1, d = pin_hole_dia);
            translate([0, 0, -0.01]) cylinder(h = entry_chamfer, d1 = pin_hole_dia + 0.45, d2 = pin_hole_dia);
        }

    translate(near) {
        translate([0, 0, -0.5]) cylinder(h = h + 1, d = screw_clear);
        if (part == "plug") translate([0, 0, -0.5]) cylinder(h = bar_h - screw_floor + 0.5, d = head_bore);
    }

    translate(far) {
        for (z = [[screw_clear, h + 1], [head_bore, bar_h - screw_floor + 0.5]])
            if (part == "plug" || z[0] == screw_clear)
                hull() for (s = [-1, 1])
                    translate([s * screw_slot / 2 * along[0], s * screw_slot / 2 * along[1], -0.5])
                        cylinder(h = z[1], d = z[0]);
    }

    // Clears the bump next to the window
    translate([nub_at - nub_relief[0] / 2, -nub_relief[1] / 2, h - nub_relief[2]])
        cube([nub_relief[0], nub_relief[1], nub_relief[2] + 0.02]);

    label("D+",  -3.2,  1.5);
    label("D-",   5.7,  1.5);
    label("GND", -4.4, -1.5);
}
