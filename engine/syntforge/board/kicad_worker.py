# SPDX-License-Identifier: GPL-3.0-or-later
"""Runs inside KiCad's own Python interpreter (needs ``pcbnew``). Standard library only.

Usage: kicad_worker.py <probe|build|route-import|measure> <job.json>
"""

import json
import sys

import pcbnew

MM = pcbnew.ToMM


def nm(v):
    return pcbnew.FromMM(float(v))


def vec(x, y):
    return pcbnew.VECTOR2I(nm(x), nm(y))


def load(root, lib_id):
    lib, name = lib_id.split(":", 1)
    fp = pcbnew.FootprintLoad(f"{root}/{lib}.pretty", name)
    if fp is None:
        raise SystemExit(f"Footprint {lib_id} not found")
    fp.SetFPID(pcbnew.LIB_ID(lib, name))
    return fp


def probe(job):
    out = {}
    for lib_id in job["footprints"]:
        fp = load(job["root"], lib_id)
        poly = fp.GetCourtyard(pcbnew.F_CrtYd)
        box = poly.BBox()
        line = poly.Outline(0)
        pts = [[MM(line.CPoint(i).x), MM(line.CPoint(i).y)] for i in range(line.PointCount())]
        fab, front = [], None
        for g in fp.GraphicalItems():
            if g.GetClass() != "PCB_SHAPE":
                continue
            b = g.GetBoundingBox()
            if g.GetLayer() == pcbnew.F_Fab:
                fab.append(MM(b.GetBottom()))
            if g.GetLayer() == pcbnew.Dwgs_User and b.GetWidth() > nm(5):
                front = MM(b.GetCenter().y)
        out[lib_id] = {
            "box": [MM(box.GetLeft()), MM(box.GetTop()), MM(box.GetRight()), MM(box.GetBottom())],
            "outline": pts,
            "pads": [[p.GetNumber(), MM(p.GetPosition().x), MM(p.GetPosition().y)] for p in fp.Pads() if p.GetNumber()],
            "front": front if front is not None else max(fab, default=MM(box.GetBottom())),
        }
    return out


def edge(board, x1, y1, x2, y2, mid=None):
    s = pcbnew.PCB_SHAPE(board)
    s.SetLayer(pcbnew.Edge_Cuts)
    s.SetWidth(nm(0.1))
    if mid:
        s.SetShape(pcbnew.SHAPE_T_ARC)
        s.SetArcGeometry(vec(x1, y1), vec(*mid), vec(x2, y2))
    else:
        s.SetShape(pcbnew.SHAPE_T_SEGMENT)
        s.SetStart(vec(x1, y1))
        s.SetEnd(vec(x2, y2))
    board.Add(s)


def outline(board, x0, y0, w, h, r):
    x1, y1, k = x0 + w, y0 + h, r * (1 - 2**-0.5)
    edge(board, x0 + r, y0, x1 - r, y0)
    edge(board, x1 - r, y0, x1, y0 + r, (x1 - k, y0 + k))
    edge(board, x1, y0 + r, x1, y1 - r)
    edge(board, x1, y1 - r, x1 - r, y1, (x1 - k, y1 - k))
    edge(board, x1 - r, y1, x0 + r, y1)
    edge(board, x0 + r, y1, x0, y1 - r, (x0 + k, y1 - k))
    edge(board, x0, y1 - r, x0, y0 + r)
    edge(board, x0, y0 + r, x0 + r, y0, (x0 + k, y0 + k))


def pour(board, job, layer, net):
    (ox, oy), w, h, m = job["origin"], job["width"], job["height"], 0.5
    z = pcbnew.ZONE(board)
    z.SetLayer(layer)
    z.SetNetCode(board.FindNet(net).GetNetCode())
    z.SetLocalClearance(nm(0.25))
    z.SetMinThickness(nm(0.25))
    z.SetThermalReliefGap(nm(0.3))
    z.SetThermalReliefSpokeWidth(nm(0.35))
    z.SetIslandRemovalMode(pcbnew.ISLAND_REMOVAL_MODE_ALWAYS)
    chain = z.Outline()
    chain.NewOutline()
    for x, y in ((m, m), (w - m, m), (w - m, h - m), (m, h - m)):
        chain.Append(nm(ox + x), nm(oy + y))
    board.Add(z)


def build(job):
    board = pcbnew.LoadBoard(job["pcb"])  # an empty board, so that the project's net classes apply
    ox, oy = job["origin"]
    nets = {}
    for name in job["nets"]:
        nets[name] = pcbnew.NETINFO_ITEM(board, name)
        board.Add(nets[name])
    for c in job["components"]:
        fp = load(job["root"], c["footprint"])
        fp.SetReference(c["ref"])
        fp.SetValue(c["value"])
        x, y, r = c["at"]
        board.Add(fp)
        fp.SetPosition(vec(ox + x, oy + y))
        fp.SetOrientationDegrees(r)
        if c.get("path"):
            fp.SetPath(pcbnew.KIID_PATH(c["path"]))
        for name, value in c.get("fields", {}).items():
            fp.SetField(name, value)
            for f in fp.GetFields():
                if f.GetName() == name:
                    f.SetVisible(False)
        fp.Value().SetVisible(False)
        fp.Reference().SetVisible(False)  # the fabrication layer already carries it inside the outline
        for pad in fp.Pads():
            net = c["pins"].get(pad.GetNumber())
            if net:
                pad.SetNet(nets[net])
    for i, (x, y) in enumerate(job["holes"], 1):
        fp = load(job["root"], "MountingHole:MountingHole_2.7mm_M2.5")
        fp.SetReference(f"H{i}")
        fp.SetValue("M2.5")
        board.Add(fp)
        fp.SetPosition(vec(ox + x, oy + y))
        fp.SetAttributes(pcbnew.FP_BOARD_ONLY | pcbnew.FP_EXCLUDE_FROM_BOM | pcbnew.FP_EXCLUDE_FROM_POS_FILES)
        fp.Reference().SetVisible(False)
        fp.Value().SetVisible(False)
    outline(board, ox, oy, job["width"], job["height"], job["corner"])
    title = pcbnew.PCB_TEXT(board)
    title.SetText(job["marking"])
    title.SetLayer(pcbnew.B_SilkS)
    title.SetMirrored(True)
    title.SetTextSize(vec(1.4, 1.4))
    title.SetTextThickness(nm(0.2))
    title.SetPosition(vec(ox + job["width"] / 2, oy + job["height"] / 2))
    board.Add(title)
    pcbnew.SaveBoard(job["pcb"], board)
    return routing_geometry(board, ox, oy)


def routing_geometry(board, ox, oy):
    """Pads, holes and copper keepouts in board coordinates, for the router."""
    pads, holes, keepouts = [], [], []
    for fp in board.GetFootprints():
        for p in fp.Pads():
            b, c = p.GetBoundingBox(), p.GetPosition()
            drill = MM(max(p.GetDrillSize().x, p.GetDrillSize().y))
            if p.GetAttribute() == pcbnew.PAD_ATTRIB_NPTH:
                keep = 3.5 if fp.GetReference().startswith("H") else drill / 2 + 0.2
                holes.append([MM(c.x) - ox, MM(c.y) - oy, keep])
                continue
            layers = p.IsOnLayer(pcbnew.F_Cu) + 2 * p.IsOnLayer(pcbnew.B_Cu)
            if layers:
                box = [MM(b.GetLeft()) - ox, MM(b.GetTop()) - oy, MM(b.GetRight()) - ox, MM(b.GetBottom()) - oy]
                pads.append({"net": p.GetNetname(), "box": box, "layers": layers, "hole": drill > 0})
        for z in fp.Zones():
            if z.GetIsRuleArea() and z.GetDoNotAllowTracks():
                line = z.Outline().Outline(0)
                pts = [line.CPoint(i) for i in range(line.PointCount())]
                keepouts.append([[MM(q.x) - ox, MM(q.y) - oy] for q in pts])
    return {"pads": pads, "holes": holes, "keepouts": keepouts}


def route_import(job):
    board = pcbnew.LoadBoard(job["pcb"])
    ox, oy = job["origin"]
    codes = {name: board.FindNet(name).GetNetCode() for name in job["widths"]}
    for net, layer, x1, y1, x2, y2 in job["segments"]:
        track = pcbnew.PCB_TRACK(board)
        track.SetStart(vec(ox + x1, oy + y1))
        track.SetEnd(vec(ox + x2, oy + y2))
        track.SetWidth(nm(job["widths"][net]))
        track.SetLayer((pcbnew.F_Cu, pcbnew.B_Cu)[layer])
        track.SetNetCode(codes[net])
        board.Add(track)
    for net, x, y in job["vias"]:
        via = pcbnew.PCB_VIA(board)
        via.SetPosition(vec(ox + x, oy + y))
        via.SetWidth(nm(0.5))
        via.SetDrill(nm(0.3))
        via.SetNetCode(codes[net])
        board.Add(via)
    for layer in (pcbnew.F_Cu, pcbnew.B_Cu):
        pour(board, job, layer, "GND")
    pcbnew.ZONE_FILLER(board).Fill(board.Zones())
    pcbnew.SaveBoard(job["pcb"], board)
    return measure(job)


def measure(job):
    board = pcbnew.LoadBoard(job["pcb"])
    widths, length, vias = {}, {}, 0
    for t in board.GetTracks():
        if t.GetClass() == "PCB_VIA":
            vias += 1
            continue
        n = t.GetNetname()
        w = MM(t.GetWidth())
        widths[n] = min(widths.get(n, w), w)
        length[n] = length.get(n, 0) + MM(t.GetLength())
    pads = {}
    for fp in board.GetFootprints():
        for p in fp.Pads():
            if p.GetNumber():
                pads[f"{fp.GetReference()}.{p.GetNumber()}"] = [p.GetNetname(), MM(p.GetPosition().x), MM(p.GetPosition().y)]
    return {"min_width": widths, "length": length, "vias": vias, "pads": pads}


if __name__ == "__main__":
    with open(sys.argv[2], encoding="utf-8") as f:
        job = json.load(f)
    result = {"probe": probe, "build": build, "route-import": route_import, "measure": measure}[sys.argv[1]](job)
    with open(job["result"], "w", encoding="utf-8") as f:
        json.dump(result, f)
