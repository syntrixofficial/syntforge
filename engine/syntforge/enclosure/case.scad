// SPDX-License-Identifier: MIT-0
// ---------------------------------------------------------------------------
// Parametric two-part case. All dimensions in millimetres.
//
// Origin: front left corner of the circuit board, seen from above.
// +Y runs from the connector edge to the back, +Z up from the outside floor.
// Print the base as shown and the lid upside down; neither needs supports.
// ---------------------------------------------------------------------------
$fn = 48;
e = 0.01;

z_pcb   = floor_t + standoff_h;            // underside of the board
z_top   = z_pcb + pcb_t;                   // component side of the board
z_seam  = z_top + headroom;                // top of the base walls, inside of the lid
z_out   = z_seam + lid_t;

in_x0 = -gap_xy;            in_x1 = in_x0 + inside[0];
in_y0 = -gap_xy;            in_y1 = in_y0 + inside[1];

module slab(x0, y0, x1, y1, r, h) {
    linear_extrude(h) offset(r) offset(-r) translate([x0, y0]) square([x1 - x0, y1 - y0]);
}
module outer(h) { slab(in_x0 - wall, in_y0 - wall, in_x1 + wall, in_y1 + wall, corner_r, h); }
module inner(h, inset = 0) {
    slab(in_x0 + inset, in_y0 + inset, in_x1 - inset, in_y1 - inset, max(corner_r - wall - inset, 0.5), h);
}

// ---- base ----------------------------------------------------------------------------------
module base() {
    difference() {
        union() {
            difference() {
                outer(z_seam);
                translate([0, 0, floor_t]) inner(z_seam);
            }
            for (p = screws) translate([p[0], p[1], floor_t - e]) cylinder(d = boss_d, h = standoff_h + e);
            // columns without a board under them end where the board's top side would be
            for (p = extra_screws) translate([p[0], p[1], floor_t - e]) cylinder(d = boss_d, h = standoff_h + pcb_t + e);
            if (battery[2] > 0) battery_cradle();
            if (wall_mount) mounting_ears();
            custom_base_add();
        }
        for (p = concat(screws, extra_screws)) translate([p[0], p[1], -e]) {
            cylinder(d = screw_clear_d, h = z_seam);
            cylinder(d = head_d, h = head_h);
        }
        for (w = windows) window_cut(w);
        for (v = wall_vents) translate([v[0], v[1], v[2]]) cube([v[3], v[4], v[5]], center = true);
        if (!wall_mount) for (p = feet) translate([p[0], p[1], -e]) cylinder(d = 8.4, h = 0.6);
        custom_base_cut();
    }
}

// w = [x centre, z centre, width, height, corner radius]
module window_cut(w) {
    r = min(w[4], w[2] / 2 - e, w[3] / 2 - e);
    translate([w[0], in_y0 + e, w[1]]) rotate([90, 0, 0]) linear_extrude(wall + 1)
        offset(r) offset(-r) square([w[2], w[3]], center = true);
}

// battery = [x, y, width, length, thickness], lying flat on the floor beside the board
module battery_cradle() {
    x = battery[0]; y = battery[1]; w = battery[2]; l = battery[3]; h = battery[4] * 0.6; t = 1.6;
    difference() {
        translate([x - t, y - t, floor_t - e]) cube([w + 2 * t, l + 2 * t, h]);
        translate([x, y, floor_t - 2 * e]) cube([w, l, h + 1]);
        translate([x - t - 1, y + l - 14, floor_t + 1.5]) cube([t + 2, 9, h]);           // lead exit
        translate([x + 8, y - t - 1, floor_t - 2 * e]) cube([w - 16, l + 2 * t + 2, h + 1]);  // strap and finger room
    }
}

module mounting_ears() {
    d = 16;
    y = (in_y0 + in_y1) / 2;
    for (s = [[in_x0 - wall, -1], [in_x1 + wall, 1]]) difference() {
        hull() {
            translate([s[0] + s[1] * d * 0.62, y, 0]) cylinder(d = d, h = 3.2);
            translate([s[0] - s[1] * 1, y - d * 0.9, 0]) cube([e, d * 1.8, 3.2]);
        }
        translate([s[0] + s[1] * d * 0.62, y, -e]) cylinder(d = 4.5, h = 4);
        translate([s[0] + s[1] * d * 0.62, y, 1.6]) cylinder(d1 = 4.5, d2 = 8.4, h = 1.65);
        translate([in_x0, in_y0, floor_t]) cube([inside[0], inside[1], 5]);
    }
}

// ---- lid -----------------------------------------------------------------------------------
module lid() {
    difference() {
        union() {
            translate([0, 0, z_seam]) outer(lid_t);
            lip();
            for (p = screws) post(p, clamp_gap);
            for (p = extra_screws) post(p, clamp_gap);
            if (button[2] > 0) translate([button[0], button[1], button_z]) cylinder(d = 5, h = z_seam - button_z + e);
            custom_lid_add();
        }
        for (p = concat(screws, extra_screws)) translate([p[0], p[1], z_top + clamp_gap - e]) {
            cylinder(d = insert_d, h = insert_depth);
            cylinder(d1 = insert_d + 0.8, d2 = insert_d, h = 0.6);
        }
        for (h = lid_holes) translate([h[0], h[1], z_seam - e]) {
            cylinder(d = h[2], h = lid_t + 1);
            if (h[3] > 0) translate([0, 0, lid_t - 1]) cylinder(d = h[3], h = 2);  // rebate for a clear disc
        }
        for (v = lid_vents) translate([v[0], v[1], z_seam + lid_t / 2]) slot(v[2], v[3], lid_t + 2);
        if (button[2] > 0) button_slit();
        custom_lid_cut();
    }
}

module post(p, gap) { translate([p[0], p[1], z_top + gap]) cylinder(d = boss_d, h = z_seam - z_top - gap + e); }

module slot(l, w, h) { translate([0, 0, -h / 2]) linear_extrude(h) hull() for (s = [-1, 1]) translate([s * (l - w) / 2, 0]) circle(d = w); }

module lip() {
    difference() {
        translate([0, 0, z_seam - lip_h]) inner(lip_h + e, lip_gap);
        translate([0, 0, z_seam - lip_h - 1]) inner(lip_h + 1, lip_gap + lip_t);
        for (b = lip_clear) translate([b[0], b[1], z_seam - lip_h - 1]) cube([b[2], b[3], lip_h + 1]);
    }
}

// button = [x, y, tongue length, tongue width, direction in degrees]
// A U-shaped slit frees a thinned tongue that flexes and presses the switch on the board.
module button_slit() {
    l = button[2]; w = button[3]; s = 1.0;
    translate([button[0], button[1], z_seam]) rotate(button[4]) {
        translate([0, 0, -e]) linear_extrude(lid_t + 1) difference() {
            translate([-w / 2 - s, -w / 2 - s]) square([l + w / 2 + s, w + 2 * s]);
            translate([-w / 2, -w / 2]) square([l + w / 2 + s + 1, w]);
        }
        translate([4.5, -w / 2, -e]) cube([l - 4.5, w, lid_t - tongue_t]);
    }
}

if (part == "base") base();
if (part == "lid") lid();
if (part == "lid_print") rotate([180, 0, 0]) translate([0, 0, -z_out]) lid();
if (part == "assembly") { color("SlateGray") base(); color("LightGray") lid(); }
