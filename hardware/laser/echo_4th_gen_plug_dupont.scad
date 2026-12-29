// Echo 4th Gen (L4S3RE) Dupont Plug
// Version 1.3 - tips stick out 4 mm instead of 3 mm
// Version 1.2 - looser housing pockets (0.25 instead of 0.10) and entry chamfer
// Version 1.1 - tips stick out 3 mm instead of 2 mm
// Version 1.0 - based on the pogo pin plug, changed to 3 male Dupont connectors
//
// Push three single male Dupont connectors in from the cap side (large face)
// until the housings hit the stop. The tips then stick out tip_out past the plug.
// Three positions: TM1 (D+), TM2 (D-), TM6 (GND). Labels are engraved on the cap.
// -Y = toward the notch beside the socket (notch in the cap edge). +Z = into the Echo.
// Prints cap down with no supports.

/* [Dupont connector - measure yours!] */
pin_len       = 6.50;   // Metal pin length, from housing face to tip
tip_out       = 4.00;   // Tips past the end of the plug
housing_w     = 2.54;   // Plastic housing, square
housing_clear = 0.25;   // Total, bigger = looser fit
entry_chamfer = 0.30;   // Widens the opening, offsets elephant foot on the first layers
pin_hole_dia  = 1.20;   // 0.64 mm square pin = 0.91 mm across corners

/* [Socket in the Echo] */
socket_w     = 9.48;
socket_d     = 6.48;
socket_depth = 6.97;

/* [Plug] */
clearance    = 0.20;    // Total, per direction
plug_gap     = 0.20;    // Plug stops short of the bottom of the hole
plug_r       = 1.40;    // Plug corner radius
tip_chamfer  = 0.40;    // Lead-in at the plug tip

/* [Cap] */
cap_w        = 20.00;
cap_d        = 16.00;
cap_h        = 3.00;
cap_r        = 6.00;    // Corner radius
cap_notch_d  = 6.00;    // Orientation notch, same side as the one on the Echo
cap_round    = 1.20;    // Chamfer on the outer edge

/* [Pad grid] */
pad_pitch    = 2.70;    // Estimated from photos
grid_x       = 0;       // Shift the whole grid if the pads are off center
grid_y       = 0;

/* [Hidden] */
$fn = 96;

// 1 = connector. Columns run from -X to +X.
// Row 0 (notch side):  TM2, TM3, TM4
// Row 1 (power side):  TM1, TM6, TM5
pin_map = [
    [1, 0, 0],
    [1, 1, 0]
];

// --- Derived ---
plug_w       = socket_w - clearance;
plug_d       = socket_d - clearance;
plug_h       = socket_depth - plug_gap;
total_h      = cap_h + plug_h;
pocket_w     = housing_w + housing_clear;
pocket_depth = total_h + tip_out - pin_len;     // Housing stop, from the cap face
funnel_h     = (pocket_w - pin_hole_dia) / 2;   // 45 deg: guides the pin, needs no support

assert(pocket_depth > 1, "pin_len too long: housing pocket gets too shallow");
assert(pocket_depth + funnel_h < total_h - 0.5, "pin_len too short: no material left at the tip");
echo(pocket_depth = pocket_depth);

module rrect(w, d, r) {
    offset(r = r) square([w - 2 * r, d - 2 * r], center = true);
}

module cap_body() {
    hull() {
        linear_extrude(0.01) rrect(cap_w - 2 * cap_round, cap_d - 2 * cap_round, cap_r - cap_round);
        translate([0, 0, cap_round]) linear_extrude(cap_h - cap_round) rrect(cap_w, cap_d, cap_r);
    }
}

module plug_body() {
    linear_extrude(plug_h - tip_chamfer) rrect(plug_w, plug_d, plug_r);
    hull() {
        translate([0, 0, plug_h - tip_chamfer])
            linear_extrude(0.01) rrect(plug_w, plug_d, plug_r);
        translate([0, 0, plug_h - 0.01])
            linear_extrude(0.01) rrect(plug_w - 2 * tip_chamfer, plug_d - 2 * tip_chamfer, plug_r - tip_chamfer);
    }
}

module label(t, x, y) {
    translate([x, y, -0.01]) linear_extrude(0.6) mirror([1, 0, 0])
        text(t, size = 2.4, font = "Liberation Sans:style=Bold", halign = "center", valign = "center");
}

module at_pins() {
    for (row = [0 : 1], col = [0 : 2])
        if (pin_map[row][col] == 1)
            translate([grid_x + (col - 1) * pad_pitch, grid_y + (row - 0.5) * pad_pitch])
                children();
}

module dupont_cutout() {
    // Housing pocket; the offsets merge neighbours (the wall between would be unprintable)
    translate([0, 0, -0.5]) linear_extrude(pocket_depth + 0.5)
        offset(delta = -0.2) offset(delta = 0.2)
            at_pins() square(pocket_w, center = true);

    at_pins() {
        // Entry chamfer at the cap face
        translate([0, 0, -0.01]) hull() {
            linear_extrude(0.01) square(pocket_w + 2 * entry_chamfer, center = true);
            translate([0, 0, entry_chamfer]) linear_extrude(0.01) square(pocket_w, center = true);
        }
        // Funnel from the housing stop down to the pin hole
        translate([0, 0, pocket_depth - 0.01]) hull() {
            linear_extrude(0.01) square(pocket_w, center = true);
            translate([0, 0, funnel_h]) linear_extrude(0.01) circle(d = pin_hole_dia);
        }
        translate([0, 0, pocket_depth]) cylinder(h = total_h - pocket_depth + 1, d = pin_hole_dia);
    }
}

module plug() {
    difference() {
        union() {
            cap_body();
            translate([0, 0, cap_h]) plug_body();
        }

        dupont_cutout();

        // Orientation notch, matches the one beside the socket
        translate([0, -cap_d / 2, -0.5]) cylinder(h = cap_h + 1, d = cap_notch_d);

        // Pad labels, mirrored so they read correctly on the outer face
        label("D+", -6.5,  2.0);
        label("D-", -6.5, -2.0);
        label("G",   0,    4.6);
    }
}

plug();
