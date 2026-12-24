// sfroute: deterministic two-layer PCB router using negotiated congestion (PathFinder).
//
// Nets may overlap at first; every iteration raises the price of shared copper until each net has
// found its own way. Clearances are resolved per net class on a fine grid. The result carries no
// authority by itself: the caller always has KiCad's DRC check it.
//
// Input and output are line based, millimetres, see syntforge/board/routing.py.
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <iostream>
#include <map>
#include <queue>
#include <string>
#include <vector>

using std::vector;

struct Rect { double x0, y0, x1, y1; int layers; int net; bool hole; };
struct Circle { double x, y, r; };
struct Poly { vector<std::pair<double, double>> p; };
struct Net { std::string name; double width, clearance; int cls = 0; vector<int> pads; };
struct Seg { double x1, y1, x2, y2; int layer; };

static double G = 0.1, W, H, EDGE = 0.3, VIA_D = 0.5, HOLE_GAP = 0.25, VIA_DRILL = 0.3;
static int NX, NY, N;
static const double EPS = 0.015;  // covers the sagitta between neighbouring grid nodes
static vector<Rect> pads;
static vector<Circle> npth;
static vector<Poly> keep;
static vector<Net> nets;

static inline int id(int l, int x, int y) { return (l * NY + y) * NX + x; }

static double rectDist(const Rect& r, double x, double y) {
  double dx = std::max({r.x0 - x, 0.0, x - r.x1}), dy = std::max({r.y0 - y, 0.0, y - r.y1});
  return std::hypot(dx, dy);
}
static double polyDist(const Poly& P, double x, double y) {
  bool in = false; double best = 1e9; size_t n = P.p.size();
  for (size_t i = 0, j = n - 1; i < n; j = i++) {
    double x1 = P.p[j].first, y1 = P.p[j].second, x2 = P.p[i].first, y2 = P.p[i].second;
    if ((y1 > y) != (y2 > y) && x < (x2 - x1) * (y - y1) / (y2 - y1) + x1) in = !in;
    double dx = x2 - x1, dy = y2 - y1, L = dx * dx + dy * dy;
    double t = L ? std::clamp(((x - x1) * dx + (y - y1) * dy) / L, 0.0, 1.0) : 0;
    best = std::min(best, std::hypot(x - x1 - t * dx, y - y1 - t * dy));
  }
  return in ? 0 : best;
}

struct Class { double width, clearance; };
static vector<Class> classes;                 // track classes; the via is handled separately
static vector<vector<int16_t>> hard;          // per class: 0 free, k+1 only net k may enter, -1 blocked
static vector<int16_t> hardVia;               // one layer, applies to the whole stack
static vector<vector<uint8_t>> soft;          // per class: nets already claiming this node
static vector<uint8_t> softVia;
static vector<float> hist;

static void claim(int16_t& cell, int net) {
  int16_t v = net < 0 ? -1 : int16_t(net + 1);
  if (cell == 0) cell = v; else if (cell != v) cell = -1;
}

template <class F> static void stampArea(double x0, double y0, double x1, double y1, F f) {
  int a = std::max(0, int(std::floor(x0 / G))), b = std::min(NX - 1, int(std::ceil(x1 / G)));
  int c = std::max(0, int(std::floor(y0 / G))), d = std::min(NY - 1, int(std::ceil(y1 / G)));
  for (int y = c; y <= d; y++) for (int x = a; x <= b; x++) f(x, y);
}

static void buildHard() {
  hard.assign(classes.size(), vector<int16_t>(2 * N, 0));
  hardVia.assign(N, 0);
  double vr = VIA_D / 2;
  auto obstacles = [&](double half, auto&& mark, bool via, double clr) {
    for (int y = 0; y < NY; y++) for (int x = 0; x < NX; x++) {
      double px = x * G, py = y * G, m = half + EDGE + EPS;
      if (px < m || py < m || px > W - m || py > H - m) mark(x, y, 3, -1);
    }
    for (auto& c : npth) {
      double r = c.r + half + EPS;
      stampArea(c.x - r, c.y - r, c.x + r, c.y + r, [&](int x, int y) {
        if (std::hypot(x * G - c.x, y * G - c.y) < r) mark(x, y, 3, -1); });
    }
    for (auto& k : keep) {
      double x0 = 1e9, y0 = 1e9, x1 = -1e9, y1 = -1e9;
      for (auto& q : k.p) { x0 = std::min(x0, q.first); x1 = std::max(x1, q.first); y0 = std::min(y0, q.second); y1 = std::max(y1, q.second); }
      double r = half + EPS;
      stampArea(x0 - r, y0 - r, x1 + r, y1 + r, [&](int x, int y) { if (polyDist(k, x * G, y * G) < r) mark(x, y, 3, -1); });
    }
    for (auto& p : pads) {
      double c = std::max(clr, p.net >= 0 ? nets[p.net].clearance : clr);
      double r = half + c + EPS;
      stampArea(p.x0 - r, p.y0 - r, p.x1 + r, p.y1 + r, [&](int x, int y) {
        double d = rectDist(p, x * G, y * G);
        if (d < r) mark(x, y, p.layers, p.net);
        // no via inside or touching a solder pad, and keep drills apart, even on the same net
        if (via && d < (p.hole ? VIA_DRILL / 2 + HOLE_GAP : vr + 0.03)) mark(x, y, 3, -1);
      });
    }
  };
  for (size_t k = 0; k < classes.size(); k++)
    obstacles(classes[k].width / 2, [&](int x, int y, int layers, int net) {
      for (int l = 0; l < 2; l++) if (layers >> l & 1) claim(hard[k][id(l, x, y)], net); }, false, classes[k].clearance);
  
  obstacles(vr, [&](int x, int y, int, int net) { claim(hardVia[y * NX + x], net); }, true, 0.15);
}

struct Route { vector<int> track; vector<int> via; vector<vector<int>> paths; };
static vector<Route> routes;
static vector<int> stampA; static int stampId = 0;

// add or remove a net's claim on every class map; each net counts once per node
static void occupy(int n, int sign) {
  Route& r = routes[n];
  double w = nets[n].width / 2, vr = VIA_D / 2;
  auto disks = [&](const vector<int>& nodes, bool via, double reach, auto&& hit) {
    int R = int(std::ceil(reach / G));
    for (int node : nodes) {
      int l = node / N, xy = node % N, x = xy % NX, y = xy / NX;
      for (int dy = -R; dy <= R; dy++) for (int dx = -R; dx <= R; dx++) {
        int X = x + dx, Y = y + dy;
        if (X < 0 || Y < 0 || X >= NX || Y >= NY || std::hypot(dx, dy) * G >= reach) continue;
        if (via) { hit(0, X, Y); hit(1, X, Y); } else hit(l, X, Y);
      }
    }
  };
  for (size_t k = 0; k < classes.size(); k++) {
    double clr = std::max(classes[k].clearance, nets[n].clearance), o = classes[k].width / 2 + clr + EPS;
    stampId++;
    auto hit = [&](int l, int x, int y) { int i = id(l, x, y); if (stampA[i] != stampId) { stampA[i] = stampId; soft[k][i] += sign; } };
    disks(r.track, false, w + o, hit);
    disks(r.via, true, vr + o, hit);
  }
  double clr = nets[n].clearance;
  stampId++;
  auto hit = [&](int, int x, int y) { int i = y * NX + x; if (stampA[i] != stampId) { stampA[i] = stampId; softVia[i] += sign; } };
  disks(r.track, false, w + vr + clr + EPS, hit);
  disks(r.via, true, 2 * vr + clr + EPS, hit);
}

static vector<float> dist; static vector<int> from; static vector<int> seen; static int seenId = 0;
static const int DX[8] = {1, 1, 0, -1, -1, -1, 0, 1}, DY[8] = {0, 1, 1, 1, 0, -1, -1, -1};

struct Q { float f; int node; bool operator<(const Q& o) const { return f > o.f || (f == o.f && node > o.node); } };

static bool search(int n, const vector<int>& sources, const vector<int8_t>& isTarget, const double box[4], double pres, vector<int>& path) {
  int k = nets[n].cls; auto& hk = hard[k]; auto& sk = soft[k]; int16_t me = int16_t(n + 1);
  const float VIA_COST = 14;
  seenId++;
  std::priority_queue<Q> q;
  auto h = [&](int node) {
    int xy = node % N; double x = xy % NX, y = xy / NX;
    double dx = std::max({box[0] - x, 0.0, x - box[2]}), dy = std::max({box[1] - y, 0.0, y - box[3]});
    return float(std::max(dx, dy) + 0.4142 * std::min(dx, dy));
  };
  auto relax = [&](int node, float d, int parent) {
    if (seen[node] == seenId && dist[node] <= d) return;
    seen[node] = seenId; dist[node] = d; from[node] = parent; q.push({d + h(node), node});
  };
  for (int s : sources) if (hk[s] == 0 || hk[s] == me) relax(s, 0, -1);
  while (!q.empty()) {
    Q t = q.top(); q.pop();
    int u = t.node; float d = dist[u];
    if (t.f > d + h(u) + 1e-3f) continue;
    if (isTarget[u]) { path.clear(); for (int v = u; v >= 0; v = from[v]) path.push_back(v); return true; }
    int l = u / N, xy = u % N, x = xy % NX, y = xy / NX, p = from[u], pd = -1;
    if (p >= 0 && p / N == l) { int px = (p % N) % NX, py = (p % N) / NX; for (int i = 0; i < 8; i++) if (px + DX[i] == x && py + DY[i] == y) pd = i; }
    for (int i = 0; i < 8; i++) {
      int X = x + DX[i], Y = y + DY[i];
      if (X < 0 || Y < 0 || X >= NX || Y >= NY) continue;
      int turn = pd < 0 ? 0 : std::abs(i - pd); if (turn > 4) turn = 8 - turn;
      if (turn > 2) continue;  // no acute corners
      int v = id(l, X, Y);
      if (hk[v] != 0 && hk[v] != me) continue;
      float step = (i & 1) ? 1.4142f : 1.0f;
      relax(v, d + step * (1 + hist[v]) * float(1 + pres * sk[v]) + 0.6f * turn, u);
    }
    if (hardVia[xy] == 0 || hardVia[xy] == me) {
      int v = u < N ? u + N : u - N;
      if (hk[v] == 0 || hk[v] == me) relax(v, d + VIA_COST * (1 + hist[v]) * float(1 + pres * softVia[xy]), u);
    }
  }
  return false;
}

static vector<vector<vector<int>>> islands;  // net -> group of touching pads -> grid nodes inside

static void buildIslands() {
  islands.resize(nets.size());
  for (size_t n = 0; n < nets.size(); n++) {
    auto& ps = nets[n].pads; vector<int> root(ps.size());
    for (size_t i = 0; i < ps.size(); i++) root[i] = int(i);
    auto find = [&](int a) { while (root[a] != a) a = root[a]; return a; };
    for (size_t i = 0; i < ps.size(); i++) for (size_t j = 0; j < i; j++) {
      Rect &a = pads[ps[i]], &b = pads[ps[j]];
      if ((a.layers & b.layers) && a.x0 <= b.x1 && b.x0 <= a.x1 && a.y0 <= b.y1 && b.y0 <= a.y1) root[find(int(i))] = find(int(j));
    }
    std::map<int, vector<int>> groups;
    for (size_t i = 0; i < ps.size(); i++) {
      Rect& p = pads[ps[i]]; auto& out = groups[find(int(i))];
      // stay inside round pads as well as rectangular ones
      double small = std::min(p.x1 - p.x0, p.y1 - p.y0), in = p.hole ? 0.2 * small : std::min(0.06, small / 4);
      for (int y = int(std::ceil((p.y0 + in) / G)); y * G <= p.y1 - in; y++) for (int x = int(std::ceil((p.x0 + in) / G)); x * G <= p.x1 - in; x++)
        for (int l = 0; l < 2; l++) if ((p.layers >> l & 1) && x >= 0 && y >= 0 && x < NX && y < NY) out.push_back(id(l, x, y));
    }
    for (auto& g : groups) islands[n].push_back(g.second);
  }
}

static bool routeNet(int n, double pres) {
  Route& r = routes[n]; r = Route();
  auto& isl = islands[n];
  if (isl.size() < 2) return true;
  vector<char> done(isl.size(), 0);
  static vector<int8_t> target; target.assign(2 * N, 0);
  size_t start = 0; for (size_t i = 0; i < isl.size(); i++) if (isl[i].size() > isl[start].size()) start = i;
  vector<int> tree = isl[start]; done[start] = 1;
  bool ok = true;
  for (size_t left = isl.size() - 1; left; left--) {
    double box[4] = {1e9, 1e9, -1e9, -1e9};
    for (size_t i = 0; i < isl.size(); i++) if (!done[i]) for (int v : isl[i]) {
      target[v] = 1; double x = (v % N) % NX, y = (v % N) / NX;
      box[0] = std::min(box[0], x); box[1] = std::min(box[1], y); box[2] = std::max(box[2], x); box[3] = std::max(box[3], y);
    }
    vector<int> path;
    if (!search(n, tree, target, box, pres, path)) { ok = false; break; }
    for (size_t i = 0; i < isl.size(); i++) if (!done[i] && std::find(isl[i].begin(), isl[i].end(), path[0]) != isl[i].end()) {
      done[i] = 1; tree.insert(tree.end(), isl[i].begin(), isl[i].end()); for (int v : isl[i]) target[v] = 0;
    }
    for (size_t i = 0; i < path.size(); i++) {
      r.track.push_back(path[i]); tree.push_back(path[i]);
      if (i && path[i] / N != path[i - 1] / N) r.via.push_back(path[i] % N);
    }
    r.paths.push_back(path);
  }
  for (auto& g : isl) for (int v : g) target[v] = 0;
  return ok;
}

static bool conflicted(int n, bool raise) {
  bool bad = false; int k = nets[n].cls;
  for (int v : routes[n].track) if (soft[k][v]) { bad = true; if (raise) hist[v] += 0.6f; }
  for (int v : routes[n].via) if (softVia[v]) { bad = true; if (raise) { hist[v] += 0.6f; hist[v + N] += 0.6f; } }
  return bad;
}

int main(int argc, char** argv) {
  int iterations = argc > 1 ? std::atoi(argv[1]) : 60;
  std::string tag; vector<int> fixed;
  while (std::cin >> tag) {
    if (tag == "board") std::cin >> W >> H;
    else if (tag == "net") { Net n; std::cin >> n.name >> n.width >> n.clearance; nets.push_back(n); }
    else if (tag == "pad") { Rect r; int h; std::cin >> r.x0 >> r.y0 >> r.x1 >> r.y1 >> r.layers >> r.net >> h; r.hole = h; if (r.net >= 0) nets[r.net].pads.push_back(int(pads.size())); pads.push_back(r); }
    else if (tag == "hole") { Circle c; std::cin >> c.x >> c.y >> c.r; npth.push_back(c); }
    else if (tag == "keepout") { int m; std::cin >> m; Poly p; for (int i = 0; i < m; i++) { double x, y; std::cin >> x >> y; p.p.push_back({x, y}); } keep.push_back(p); }
    else { std::fprintf(stderr, "unknown record %s\n", tag.c_str()); return 2; }
  }
  if (!std::cin.eof() || W <= 0 || H <= 0 || W > 500 || H > 500) { std::fprintf(stderr, "bad input\n"); return 2; }
  NX = int(W / G) + 1; NY = int(H / G) + 1; N = NX * NY;
  for (auto& n : nets) {
    size_t k = 0; while (k < classes.size() && (classes[k].width != n.width || classes[k].clearance != n.clearance)) k++;
    if (k == classes.size()) classes.push_back({n.width, n.clearance});
    n.cls = int(k);
  }
  buildHard(); buildIslands();
  soft.assign(classes.size(), vector<uint8_t>(2 * N, 0)); softVia.assign(N, 0); hist.assign(2 * N, 0);
  stampA.assign(2 * N, 0); dist.assign(2 * N, 0); from.assign(2 * N, -1); seen.assign(2 * N, 0); routes.resize(nets.size());
  vector<int> order(nets.size()); for (size_t i = 0; i < order.size(); i++) order[i] = int(i);
  auto span = [&](int n) { double a = 1e9, b = 1e9, c = -1e9, d = -1e9; for (int p : nets[n].pads) { a = std::min(a, pads[p].x0); b = std::min(b, pads[p].y0); c = std::max(c, pads[p].x1); d = std::max(d, pads[p].y1); } return c - a + d - b; };
  std::stable_sort(order.begin(), order.end(), [&](int a, int b) { return span(a) < span(b); });
  double pres = 0.4; int it = 0, open = 0;
  vector<char> need(nets.size(), 1), failed(nets.size(), 0);
  for (; it < iterations; it++) {
    for (int n : order) if (need[n]) { if (it) occupy(n, -1); failed[n] = !routeNet(n, pres); occupy(n, +1); }
    int bad = 0;
    for (int n : order) { occupy(n, -1); need[n] = conflicted(n, true); occupy(n, +1); bad += need[n]; }
    open = int(std::count(failed.begin(), failed.end(), 1));
    std::fprintf(stderr, "iteration %d: %d nets in conflict, %d unreachable\n", it + 1, bad, open);
    if (!bad) break;
    pres = std::min(pres * 1.35, 60.0);
  }
  // never emit overlapping copper: drop whatever is still in conflict and report it as unrouted
  for (int n : order) { occupy(n, -1); if (conflicted(n, false)) { std::printf("open %s\n", nets[n].name.c_str()); routes[n] = Route(); } occupy(n, +1); }
  for (size_t n = 0; n < nets.size(); n++) {
    if (failed[n]) std::printf("open %s\n", nets[n].name.c_str());
    for (auto& path : routes[n].paths) {
      size_t a = 0;
      for (size_t i = 1; i <= path.size(); i++) {
        bool cut = i == path.size();
        if (!cut) {
          int p = path[i - 1], c = path[i];
          if (p / N != c / N) cut = true;
          else if (i - 1 > a) { int q = path[i - 2]; cut = (p % NX - q % NX != c % NX - p % NX) || ((p % N) / NX - (q % N) / NX != (c % N) / NX - (p % N) / NX); }
        }
        if (!cut) continue;
        int s = path[a], e = path[i - 1];
        if (s != e) std::printf("seg %s %d %.3f %.3f %.3f %.3f\n", nets[n].name.c_str(), s / N, (s % N) % NX * G, (s % N) / NX * G, (e % N) % NX * G, (e % N) / NX * G);
        if (i < path.size() && path[i - 1] / N != path[i] / N) { std::printf("via %s %.3f %.3f\n", nets[n].name.c_str(), (e % N) % NX * G, (e % N) / NX * G); a = i; }
        else a = i - 1;
      }
    }
  }
  std::printf("done %d\n", it + 1);
}
