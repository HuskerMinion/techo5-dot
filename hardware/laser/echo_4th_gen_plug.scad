// Echo 4th Gen (L4S3RE) Pogo Plug + Pin-Depth Spacer
//
// Plugs into the hole in the cover; tape over the rounded cap to hold it.
// Three holes: TM1 (D+), TM2 (D-), TM6 (GND). Labels are engraved on the cap.
// -Y = toward the notch beside the socket (notch in the cap edge), the center side. +Z = into the Echo.
// Prints cap down with no supports.

/* [Output] */
part = "both";  // ["both", "plug", "spacer"]

$fn = 96;

// --- Device measurements (caliper) ---
socket_w     = 9.48;
socket_d     = 6.48;
socket_depth = 6.97;
pad_below    = 1.50;    // Pads below the bottom of the hole (estimate)

// --- Plug ---
clearance    = 0.20;    // Total, per direction
plug_gap     = 0.20;    // Plug stops short of the bottom of the hole
plug_r       = 1.40;    // Plug corner radius
tip_chamfer  = 0.40;    // Lead-in at the plug tip

// --- Cap ---
cap_w        = 20.00;
cap_d        = 16.00;
cap_h        = 3.00;
cap_r        = 6.00;    // Corner radius
cap_notch_d  = 6.00;    // Orientation notch, goes on the same side as the one on the Echo
cap_round    = 1.20;    // Chamfer on the outer edge, so tape lies flat

// --- Pogo pins (P100-J) ---
pin_hole_dia  = 1.68;
entry_chamfer = 0.60;
pin_preload   = 1.20;
pad_pitch     = 2.70;   // Estimated from photos
grid_x        = 0;      // Shift the whole grid if the pads are off center
grid_y        = 0;

// 1 = hole. Columns run from -X to +X.
// Row 0 (notch side):  TM2, TM3, TM4
// Row 1 (power side):  TM1, TM6, TM5
pin_map = [
    [1, 0, 0],
    [1, 1, 0]
];

// --- Derived ---
plug_w     = socket_w - clearance;
plug_d     = socket_d - clearance;
plug_h     = socket_depth - plug_gap;
protrusion = socket_depth + pad_below + pin_preload;  // Pin tips past the cap underside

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

module plug() {
    difference() {
        union() {
            cap_body();
            translate([0, 0, cap_h]) plug_body();
        }

        for (row = [0 : 1], col = [0 : 2])
            if (pin_map[row][col] == 1)
                translate([grid_x + (col - 1) * pad_pitch, grid_y + (row - 0.5) * pad_pitch, 0]) {
                    translate([0, 0, -0.5]) cylinder(h = cap_h + plug_h + 1, d = pin_hole_dia);
                    translate([0, 0, -0.01]) cylinder(h = entry_chamfer, d1 = pin_hole_dia + 0.45, d2 = pin_hole_dia);
                }

        // Orientation notch, matches the one beside the socket
        translate([0, -cap_d / 2, -0.5]) cylinder(h = cap_h + 1, d = cap_notch_d);

        // Pad labels, mirrored so they read correctly on the outer face
        label("D+", -6.2,  2.0);
        label("D-", -6.2, -2.0);
        label("G",   0,    4.6);
    }
}

// Lay the cap underside on this, push pins in until the tips touch the table
module depth_spacer() {
    difference() {
        linear_extrude(protrusion) rrect(cap_w, cap_d, cap_r);
        translate([0, 0, -0.5]) linear_extrude(protrusion + 1) rrect(plug_w + 0.8, plug_d + 0.8, plug_r + 0.4);
    }
}

if (part != "spacer") plug();

if (part != "plug")
    translate([part == "both" ? cap_w + 5 : 0, 0, 0]) depth_spacer();
