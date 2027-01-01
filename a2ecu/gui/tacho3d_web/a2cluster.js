/* A2Cluster – Audi-A2-Kombiinstrument als steuerbares 3D-Modell (three.js r160, global THREE)
   Einheiten: Millimeter. Koordinaten: x rechts, y oben, z zum Fahrer.
   Kurzform:  const c = await A2Cluster.create({variant:'tdi'}); scene.add(c.group);
              c.set({speed:87, rpm:2100}); im Render-Loop: c.update(dt); */
(() => {
'use strict';
const RAD = Math.PI / 180, SANS = '100px A2Skala, "Arial", sans-serif';
const font = px => SANS.replace('100px', px + 'px');

/* ---------- Varianten: Skalen aus den Fotos ausgemessen (Winkel: 0 = oben, + = Uhrzeigersinn) ---------- */
const SPEED240 = { knots: [[0, -126], [80, 0], [240, 126]], max: 240, major: n => n % 20 === 0,
  big: [10, 30, 50, 70, 100, 140, 180, 220], small: [0, 20, 40, 60, 80, 120, 160, 200, 240] };
const SPEED200 = { knots: [[0, -126], [80, 18], [200, 126]], max: 200, major: n => n % 20 === 0 || n === 30 || n === 50 || n === 70,
  big: [10, 30, 50, 70, 100, 140, 180], small: [0, 20, 40, 60, 80, 120, 160, 200] };
const MILE = 1.609344;
/* mph-Skala: linear bis 150 mph, innen rote km/h-Hilfsskala */
const SPEEDMPH = { knots: [[0, -126], [150 * MILE, 126]], max: 240, mph: true,   // Zahlen sitzen wie auf dem Original einzeln versetzt: Wert, x, y in mm ab Nabe
  big: [[0, -30.6, 21.5], [20, -34.5, -1.3], [40, -31.7, -19.7], [60, -15.9, -34.6], [80, 6.5, -37.9], [100, 25, -27.3], [120, 36.4, -14.2], [140, 37, 9.7]],
  sub: [[30, -33.8, 5.6], [60, -33.6, -14.8], [90, -20.3, -30], [120, -1.7, -35.6], [150, 17, -31.6], [180, 32.7, -18.6], [210, 37.2, 1.9], [240, 31.1, 20.5]] };
const DIALS = { auto: ['Passend'], kmh240: ['240 km/h', SPEED240], kmh200: ['200 km/h', SPEED200], mph: ['mph', SPEEDMPH] };
const VARIANTS = {
  tdi:    { name: '1.4 TDI',          rpmMax: 5000, red: 4500, speed: SPEED240, slot: 'glow', gears: '' },
  tdi3l:  { name: '1.2 TDI (3L)',     rpmMax: 5000, red: 4500, speed: SPEED200, slot: 'glow', gears: 'SRNE' },
  benzin: { name: '1.4 Benziner',     rpmMax: 8000, red: 6400, speed: SPEED240, slot: 'epc',  gears: '' },
  fsi:    { name: '1.6 FSI',          rpmMax: 7000, red: 5800, speed: SPEED240, slot: 'epc',  gears: '' }
};
const LOOKS = {
  standard: { name: 'Standard', face: ['#1d1e1e', '#181919', '#060606'], hub: '#26282a', ring: 'alu' },
  sline:    { name: 'S line',   face: ['#4d5455', '#454b4c', '#262a2b'], hub: '#707679', ring: 'grau' }
};
const RINGS = { alu: ['#d9dbdd', .78, .46, 1.35], grau: ['#5d6467', .45, .42, 1.1] };   // Farbe, Metall, Rauheit, Spiegelung
/* Profil der Front, aus vier Schrägfotos berechnet (z in mm, bezogen auf die Rückwand): unten gerade und schräg, zum oberen Rand hin aufrecht. Tiefe bis zur Rückwand oben rund 4 cm, unten gut 9 cm. */
const FRONT = y => -.47 * y + 3.3 * (y / 50) ** 2 + 1.9 * (y / 50) ** 3, SLOPE = y => -.47 + 6.6 * y / 2500 + 5.7 * y * y / 125000;
const DIAL = -20.5;                          // Ebene der Zifferblätter
const REST = -131.5;                       // Ruhelage der großen Zeiger
const HUB = { l: [-87.2, -3.7], r: [87.2, -3.7], temp: [-22, 48.7], fuel: [22, 48.7] };
const SMALL_OFF = -9.5;                    // Drehpunkt der kleinen Zeiger unter Ringmitte

const interp = (kn, v) => {
  if (v <= kn[0][0]) return kn[0][1];
  for (let i = 1; i < kn.length; i++) if (v <= kn[i][0]) {
    const [a, b] = [kn[i - 1], kn[i]]; return a[1] + (v - a[0]) / (b[0] - a[0]) * (b[1] - a[1]);
  }
  return kn[kn.length - 1][1];
};

/* ---------- Symbole (Vektor, Feld -50..50, y nach unten) ---------- */
const L = (g, w, ...p) => { g.lineWidth = w; g.beginPath(); p.forEach((q, i) => i ? g.lineTo(q[0], q[1]) : g.moveTo(q[0], q[1])); g.stroke(); };
const P = (g, ...p) => { g.beginPath(); p.forEach((q, i) => i ? g.lineTo(q[0], q[1]) : g.moveTo(q[0], q[1])); g.closePath(); g.fill(); };
const A = (g, w, x, y, r, a = 0, b = 360) => { g.lineWidth = w; g.beginPath(); g.arc(x, y, r, a * RAD, b * RAD); g.stroke(); };
const T = (g, t, x, y, px, narrow = 1, bold = 1) => { g.save(); g.translate(x, y); g.scale(narrow, 1); g.font = font(px); g.textAlign = 'center'; g.textBaseline = 'middle';
  g.fillText(t, 0, px * .04); g.lineWidth = px * .05 * bold; g.strokeText(t, 0, px * .04); g.restore(); };
const brakeRing = g => { A(g, 6, 0, 0, 27); A(g, 6, 0, 0, 40, 135, 225); A(g, 6, 0, 0, 40, -45, 45); };
const wave = (g, y, x0, x1) => { g.lineWidth = 6; g.beginPath(); for (let x = x0; x <= x1; x += 2) { const yy = y + Math.sin((x - x0) / 22 * Math.PI * 2) * 4; x === x0 ? g.moveTo(x, yy) : g.lineTo(x, yy); } g.stroke(); };
const lampShape = (g, s) => { g.lineWidth = 6; g.beginPath(); g.moveTo(8 * s, -26); g.lineTo(8 * s, 26); g.bezierCurveTo(48 * s, 22, 48 * s, -22, 8 * s, -26); g.closePath(); g.stroke(); };
const SYM = {
  blinkL: g => P(g, [-42, 0], [-4, -34], [-4, -16], [40, -16], [40, 16], [-4, 16], [-4, 34]),
  blinkR: g => P(g, [42, 0], [4, -34], [4, -16], [-40, -16], [-40, 16], [4, 16], [4, 34]),
  highbeam: g => { lampShape(g, 1); for (const y of [-24, -12, 0, 12, 24]) L(g, 5, [-2, y], [-44, y]); },
  sidelight: g => { for (const s of [-1, 1]) { g.lineWidth = 5; g.beginPath(); g.moveTo(8 * s, -13); g.lineTo(8 * s, 13); g.bezierCurveTo(27 * s, 11, 27 * s, -11, 8 * s, -13); g.stroke();
    L(g, 4, [29 * s, 0], [47 * s, 0]); L(g, 4, [28 * s, -8], [44 * s, -15]); L(g, 4, [28 * s, 8], [44 * s, 15]); } },
  rearfog: g => { g.save(); g.translate(4, 0); lampShape(g, -1); g.restore(); for (const y of [-18, 0, 18]) L(g, 5, [6, y], [42, y]); g.lineWidth = 5; g.beginPath(); g.moveTo(24, -30); g.bezierCurveTo(12, -12, 36, 8, 24, 30); g.stroke(); },
  esp: g => { A(g, 7, 0, 0, 37, -230, 65); P(g, [-37, 40], [-12, 42], [-19, 22]); g.lineJoin = 'round'; g.lineWidth = 6; g.beginPath(); g.moveTo(0, -23); g.lineTo(23, 15); g.lineTo(-23, 15); g.closePath(); g.stroke(); L(g, 5, [0, -9], [0, 4]); P(g, [-2.5, 7], [2.5, 7], [2.5, 11], [-2.5, 11]); },
  immo: g => { g.lineWidth = 6; g.beginPath(); g.moveTo(-22, 16); g.lineTo(-42, 13); g.bezierCurveTo(-47, 4, -40, -2, -26, -5); g.lineTo(-12, -20); g.lineTo(18, -20); g.lineTo(30, -6); g.bezierCurveTo(42, -4, 46, 2, 43, 14); g.stroke(); A(g, 5, -20, 16, 6); L(g, 7, [-2, 16], [26, 16]); A(g, 7, 31, 14, 6); L(g, 5, [4, 16], [4, 23]); },
  abs: g => { A(g, 6, 0, 0, 30); A(g, 6, 0, 0, 42, 135, 225); A(g, 6, 0, 0, 42, -45, 45); T(g, 'ABS', 0, 0, 23, .8, 1.4); },
  brake: g => { A(g, 6, 0, 0, 30); A(g, 6, 0, 0, 42, 135, 225); A(g, 6, 0, 0, 42, -45, 45); T(g, 'P', 0, 0, 38, .9, 1.4); },
  airbag: g => { T(g, 'AIR', 0, -20, 44, .62, 2); T(g, 'BAG', 0, 20, 44, .56, 2); },
  belt: g => { A(g, 6, 4, -30, 9); g.lineWidth = 6; g.beginPath(); g.moveTo(-14, 40); g.lineTo(-14, 0); g.bezierCurveTo(-12, -16, 20, -16, 22, 0); g.lineTo(22, 40); g.stroke(); L(g, 6, [20, -8], [-14, 28]); },
  mil: g => { g.lineWidth = 6; g.lineJoin = 'round'; g.beginPath(); [[-26, -12], [-12, -22], [14, -22], [22, -10], [32, -10], [32, 22], [20, 22], [12, 30], [-12, 30], [-26, 16]].forEach((q, i) => i ? g.lineTo(...q) : g.moveTo(...q)); g.closePath(); g.stroke(); L(g, 6, [-14, -34], [14, -34]); L(g, 6, [0, -34], [0, -22]); L(g, 6, [-40, -10], [-40, 16]); L(g, 6, [-40, 2], [-27, 2]); L(g, 6, [43, -14], [43, 24]); P(g, [4, -14], [-10, 6], [0, 6], [-5, 22], [11, 0], [1, 0]); },
  epc: g => T(g, 'EPC', 0, 0, 50, .55, 2),
  eco: g => T(g, 'ECO', 0, 0, 54, .56, 2),
  glow: g => { g.lineWidth = 6; g.beginPath(); g.moveTo(-46, 16); g.lineTo(-30, 16); for (let i = 0; i < 3; i++) { const x = -30 + i * 20; g.bezierCurveTo(x + 28, 16, x + 24, -18, x + 10, -18); g.bezierCurveTo(x - 4, -18, x - 8, 16, x + 20, 16); } g.lineTo(46, 16); g.stroke(); },
  battery: g => { g.lineWidth = 6; g.strokeRect(-38, -18, 76, 44); L(g, 8, [-28, -24], [-14, -24]); L(g, 8, [14, -24], [28, -24]); L(g, 5, [-28, 2], [-12, 2]); L(g, 5, [12, 2], [28, 2]); L(g, 5, [20, -6], [20, 10]); },
  temp: g => { L(g, 9, [0, -42], [0, 14]); g.beginPath(); g.arc(0, 18, 9, 0, 7); g.fill(); for (const y of [-36, -20, -4]) L(g, 7, [0, y], [22, y]); wave(g, 20, -44, -14); wave(g, 20, 14, 44); wave(g, 37, -36, 36); },
  fuel: g => { g.lineWidth = 6; g.strokeRect(-26, -36, 34, 34); g.fillRect(-29, -5, 40, 42); g.fillRect(-35, 34, 52, 8); g.lineWidth = 6; g.beginPath(); g.moveTo(10, 4); g.lineTo(20, 4); g.lineTo(20, 24); g.bezierCurveTo(22, 34, 34, 34, 34, 22); g.lineTo(34, -14); g.lineTo(18, -34); g.stroke(); },
  oil: g => { P(g, [-22, -8], [16, -8], [44, -20], [46, -14], [20, 20], [-22, 20]); L(g, 6, [-24, -2], [-42, -12]); L(g, 6, [-4, -8], [-4, -20]); L(g, 6, [-14, -20], [6, -20]); g.beginPath(); g.arc(46, 6, 5, 0, 7); g.fill(); },
  brakewarn: g => { brakeRing(g); L(g, 8, [0, -17], [0, 5]); P(g, [-4, 10], [4, 10], [4, 18], [-4, 18]); },
  pads: g => { A(g, 6, 0, 0, 25); for (const a of [118, 150, 182, 214]) { A(g, 6, 0, 0, 40, a, a + 18); A(g, 6, 0, 0, 40, a + 180, a + 198); } },
  washer: g => { g.lineWidth = 6; g.beginPath(); g.moveTo(-34, 34); g.lineTo(-44, -10); g.bezierCurveTo(-20, -28, 20, -28, 44, -10); g.lineTo(34, 34); g.closePath(); g.stroke(); L(g, 6, [0, 20], [0, -14]); for (const s of [-1, 1]) { g.lineWidth = 6; g.beginPath(); g.moveTo(0, -20); g.bezierCurveTo(4 * s, -46, 24 * s, -46, 24 * s, -26); g.stroke(); } },
  bulb: g => { A(g, 6, 0, -8, 24, 125, 415); L(g, 6, [-12, 14], [-12, 34], [12, 34], [12, 14]); L(g, 6, [-12, 24], [12, 24]); for (const a of [-150, -120, -90, -60, -30]) L(g, 5, [Math.cos(a * RAD) * 33, -8 + Math.sin(a * RAD) * 33], [Math.cos(a * RAD) * 42, -8 + Math.sin(a * RAD) * 42]); }
};
/* Lampen: Farbe, Ort (f = Blende, l/r = Zifferblatt relativ zur Nabe in mm), Größe */
const GRN = '#35e04a', RED = '#ff2436', YEL = '#ffb21c', BLU = '#3f8cff';
const LAMPS = {
  blinkL:    [GRN, 'f', -48.7, 54, 9, 'Blinker links'],     blinkR:  [GRN, 'f', 48.7, 54, 9, 'Blinker rechts'],
  highbeam:  [BLU, 'f', 0, 32, 9, 'Fernlicht'],              sidelight: [GRN, 'l', -5.6, 20, 10, 'Standlicht / Licht'],
  rearfog:   [YEL, 'l', 6.6, 20, 9, 'Nebelschluss'], esp:     [YEL, 'l', 18.5, 12.5, 9.5, 'ESP'],
  immo:      [YEL, 'l', 22.8, -1, 10.5, 'Wegfahrsperre'],    epc:     [YEL, 'l', -20.5, -1.5, 11, 'EPC'],
  glow:      [YEL, 'l', -20.5, -1.5, 10, 'Vorglühen'],       eco:     [GRN, 'l', -17, 13.5, 10, 'ECO (3L)'],
  battery:   [RED, 'r', 17.5, 13, 9, 'Batterie'],         abs:     [YEL, 'r', -9.5, 21, 10, 'ABS'],
  brake:     [RED, 'r', 5, 21, 10, 'Handbremse'],            airbag:  [RED, 'r', -20.5, 12, 11, 'Airbag'],
  belt:      [RED, 'r', 19, -4, 8.5, 'Gurt'],                  mil:     [YEL, 'r', -20.5, -2, 9.5, 'Abgaskontrolle']
};

/* ---------- FIS: 64 x 88 Pixel ----------
   Schrift und Symbole sind aus entzerrten Fotos Pixel für Pixel abgelesen.
   Belegt (klein): B C D E F H I L M N R S T 0 1 4 6 . -   (groß): 0 4 5 9 C ° + .   Rest im gleichen Stil ergänzt. */
const G5 = {}, G9 = {}, MINI = {};
const glyphs = (dst, h, src) => src.trim().split(/\s+/).forEach(e => { const i = e.indexOf('=', 1), rows = e.slice(i + 1).split('/'); while (rows.length < h) rows.push(''); dst[e.slice(0, i)] = rows; });
glyphs(G5, 7, `
A=.###./#...#/#...#/#####/#...#/#...#/#...# B=####./#...#/#...#/####./#...#/#...#/####. C=.###./#...#/#..../#..../#..../#...#/.###.
D=###../#..#./#...#/#...#/#...#/#..#./###.. E=#####/#..../#..../####./#..../#..../##### F=#####/#..../#..../####./#..../#..../#....
G=.###./#...#/#..../#.###/#...#/#...#/.###. H=#...#/#...#/#...#/#####/#...#/#...#/#...# I=###/.#./.#./.#./.#./.#./### J=....#/....#/....#/....#/....#/#...#/.###.
K=#...#/#..#./#.#../##.../#.#../#..#./#...# L=#..../#..../#..../#..../#..../#..../##### M=#...#/##.##/#.#.#/#.#.#/#...#/#...#/#...#
N=#...#/#...#/##..#/#.#.#/#..##/#...#/#...# O=.###./#...#/#...#/#...#/#...#/#...#/.###. P=####./#...#/#...#/####./#..../#..../#....
Q=.###./#...#/#...#/#...#/#.#.#/#..#./.##.# R=####./#...#/#...#/####./#.#../#..#./#...# S=.###./#...#/#..../.###./....#/#...#/.###.
T=#####/..#../..#../..#../..#../..#../..#.. U=#...#/#...#/#...#/#...#/#...#/#...#/.###. V=#...#/#...#/#...#/#...#/#...#/.#.#./..#..
W=#...#/#...#/#...#/#.#.#/#.#.#/##.##/#...# X=#...#/#...#/.#.#./..#../.#.#./#...#/#...# Y=#...#/#...#/.#.#./..#../..#../..#../..#..
Z=#####/....#/...#./..#../.#.../#..../##### Ä=#...#/.###./#...#/#...#/#####/#...#/#...# Ö=#...#/.###./#...#/#...#/#...#/#...#/.###. Ü=#...#/...../#...#/#...#/#...#/#...#/.###.
ß=.##../#..#./#..#./#.##./#...#/#...#/#.##.
0=.###./#...#/#...#/#...#/#...#/#...#/.###. 1=....#/...##/..#.#/....#/....#/....#/....# 2=.###./#...#/....#/...#./..#../.#.../##### 3=.###./#...#/....#/..##./....#/#...#/.###.
4=#...#/#...#/#...#/#####/....#/....#/....# 5=#####/#..../#..../####./....#/#...#/.###. 6=.###./#..../#..../####./#...#/#...#/.###. 7=#####/....#/....#/...#./..#../..#../..#..
8=.###./#...#/#...#/.###./#...#/#...#/.###. 9=.###./#...#/#...#/.####/....#/....#/.###.
.=...../...../...../...../...../.##../.##.. ,=...../...../...../...../..#../..#../.#... -=...../...../...../##### +=...../..#../..#../#####/..#../..#..
:=...../.##../.##../...../.##../.##.. !=..#../..#../..#../..#../..#../...../..#.. ?=.###./#...#/....#/...#./..#../...../..#.. /=....#/....#/...#./..#../.#.../#..../#....
(=...#./..#../.#.../.#.../.#.../..#../...#. )=.#.../..#../...#./...#./...#./..#../.#... *=...../#.#.#/.###./#####/.###./#.#.# &=.#.../#.#../#.#../.#.../#.#.#/#..#./.##.#
'=..#../..#../.#... "=.#.#./.#.#. _=...../...../...../...../...../...../##### %=##..#/##..#/...#./..#../.#.../#..##/#..## °=.##../#..#./#..#./.##.. ==...../...../#####/...../##### <=...#./..#../.#.../#..../.#.../..#../...#. >=#..../.#.../..#../...#./..#../.#.../#....`);
const OWN = { M: '#...#/##.##/#.#.#/#...#/#...#/#...#/#...#'.split('/'), I: '#/#/#/#/#/#/#'.split('/') };   // Schriftvariante der gelben Meldungen
glyphs(G9, 9, `
0=.####./#....#/#....#/#....#/#....#/#....#/#....#/#....#/.####. 1=.....#/....##/...#.#/.....#/.....#/.....#/.....#/.....#/.....# 2=.####./#....#/.....#/.....#/....#./...#../..#.../.#..../######
3=.####./#....#/.....#/.....#/..###./.....#/.....#/#....#/.####. 4=#....#/#....#/#....#/#....#/######/.....#/.....#/.....#/.....# 5=######/#...../#...../#...../#####./.....#/.....#/#....#/.####.
6=.####./#...../#...../#...../#####./#....#/#....#/#....#/.####. 7=######/.....#/.....#/....#./....#./...#../...#../..#.../..#... 8=.####./#....#/#....#/#....#/.####./#....#/#....#/#....#/.####.
9=.####./#....#/#....#/#....#/.#####/.....#/.....#/.....#/.####. C=.####./#....#/#...../#...../#...../#...../#...../#....#/.####. +=....../....../..#.../..#.../#####./..#.../..#... -=....../....../....../....../#####.
°=..##../.#..#./.#..#./..##.. .=......./....../....../....../....../....../....../##/## :=../../##/##/../##/##`);
glyphs(MINI, 4, `L=#./#./#./## 1=.#/##/.#/.# 0=.#./#.#/#.#/.#. k=#../#.#/##./#.# m=...../##.#./#.#.#/#.#.# h=#../##./#.#/#.# p=##./#.#/##./#.. g=.##/#.#/.##/##. s=.##/#../..#/##. Ø=..##.#/.#..#./#..#.#/#.#..#/.#..#./#.##..`);
/* Wischwasser: Behälter 18 x 12 ab Spalte 23, Zeile 8; Tropfen je Phase (Spalte, Zeile, Breite, Höhe) */
const WASH = '.....##....##...../....###....###..../..####......####../.###..........###./##..............##/##..............##/##..............##/##..............##/###...#....#...###/####.###..###.####/##################/.################.'.split('/');
const DROPS = [[[21, 4, 2, 2], [24, 1, 2, 2], [27, 1, 2, 2], [30, 3, 4, 2], [35, 1, 2, 2], [38, 1, 2, 2], [41, 4, 2, 2]], [[22, 5, 2, 1], [23, 2, 2, 2], [26, 1, 2, 1], [29, 1, 1, 1], [34, 1, 1, 1], [36, 1, 2, 1], [39, 2, 2, 2], [40, 5, 2, 1]]];
/* Vollbild-Symbole: 49 Zeilen ab Zeile 26, je Zeile 16 Hexziffern; Tank und Bremsbelag: 24 Zeilen ab Zeile 0 */
const ICON = {
temp: ['0000000000000000000000018000000000000003c000000000000007e000000000000007e000000000000007e000000000000007fff0000000000007fff0000000000007fff0000000000007fff0000000000007e000000000000007e000000000000007e000000000000007e000000000000007fff0000000000007fff0000000000007fff0000000000007fff0000000000007e000000000000007e000000000000007e000000000000007e000000000000007fff0000000000007fff0000000000007fff0000000000007fff0000000000007e000000000000007e000000000000007e000000000000007e000000000000007e00000000000000ff000000000e03e1ff87c070000f07f1ff8fe0f0000ffff9ff9ffff0000ffff9ff9ffff00001fc18ff183f800000f8087e101f00000000000000000000000000000000000000000000000000000003e03e03e000000007f07f07f0000000ffffffffff000000ffffffffff000000fc1fc1fc1f000000f80f80f80f00000000000000000000000000000000000',
    '0000000000000000000000018000000000000003c000000000000007e000000000000007e000000000000007e000000000000007fff0000000000007fff0000000000007fff0000000000007fff0000000000007e000000000000007e000000000000007e000000000000007e000000000000007fff0000000000007fff0000000000007fff0000000000007fff0000000000007e000000000000007e000000000000007e000000000000007e000000000000007fff0000000000007fff0000000000007fff0000000000007fff0000000000007e000000000000007e000000000000007e000000000000007e000000000000007e00000000000000ff000000000f80f9ff81f010000fc1f9ff83f830000ffff9ff9ffff0000ffff9ff9ffff000007f00ff1e0fe000003e007e1c07c0000000000000000000000000000000000000000000000000000080f80f80f8000000c1fc1fc1fc000000ffffffffff000000ffffffffff0000007f07f07f070000003e03e03e0300000000000000000000000000000000000'],   // zwei Phasen, die Wellen wandern um 2 Pixel
  brakewarn: '0000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000401ff80200000000e07ffe0700000001f1ffff8f80000003e3ffffc7c0000003c7f00fe3c0000007cfc003f3e00000079f03c0f9e000000f9e03c079f000000f3e03c07cf000000f3c03c03cf000001f7c03c03ef800001e7803c01e7800001e7803c01e7800001e7803c01e7800001e7803c01e7800001e7803c01e7800001e7803c01e7800001e7800001e7800001e7800001e7800001f7c00003ef800000f3c03c03cf000000f3e03c07cf000000f9e03c079f00000079f03c0f9e0000007cfc003f3e0000003c7f00fe3c0000003e3ffffc7c0000001f1ffff8f80000000e07ffe0700000000401ff80200000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000',
  pads: '000000000000000000000000000000000000020ff04000000000071ff8e0000000000e381c70000000001c6006380000000018c003180000000000c00300000000003180018c000000003180018c000000003180018c000000003180018c000000003180018c000000003180018c0000000000c003000000000018c00318000000001c600638000000000e381c7000000000071ff8e000000000020ff04000000000000000000000000000000000000000000000000000000000000000000000',
  fuel: '00000000000000000000000000000000000000ff00000000000001ffb800000000000181bc000000000001818e0000000000018187000000000001818780000000000181830000000000018183000000000001ffe3000000000001fff3000000000001fff3000000000001c3b3000000000001c3b3000000000001c3b3000000000001c3b3000000000001c3b3000000000001c3bf000000000001ff9e000000000003ffc0000000000003ffc000000000000000000000000000000000000000'
};

/* Warnungen: gelbe überschreiben die Radiozeilen oben, rote den Mittelteil. Mehrere wechseln sich ab. */
const WARN = {
  fuel: ['Tanken', 'gelb'], washer: ['Wischwasser', 'gelb'], pads: ['Bremsbelag', 'gelb'], stoplight: ['Bremslicht', 'gelb', ['BREMS', 'LICHT']],
  brake: ['Bremse', 'rot', 'brakewarn'], coolant: ['Kühlmittel', 'rot', 'temp'], oil: ['Öldruck', 'rot', 'oil']
};
class Fis {
  constructor() { this.b = new Uint8Array(64 * 88); this.icons = {}; this.phase = 0; }
  px(x, y, v = 1) { if (x >= 0 && x < 64 && y >= 0 && y < 88) this.b[y * 64 + x] = v; }
  rect(x, y, w, h, v = 1) { for (let j = 0; j < h; j++) for (let i = 0; i < w; i++) this.px(x + i, y + j, v); }
  put(rows, x, y, v = 1) { rows.forEach((r, j) => { for (let i = 0; i < r.length; i++) if (r[i] === '#') this.px(x + i, y + j, v); }); }
  static g(c, own) { if (own && OWN[c]) return OWN[c]; return G5[c] || G5[c.toUpperCase()] || G5['?']; }
  width(t, own) { let n = -1; for (const c of t) n += c === ' ' ? 6 : Fis.g(c, own)[0].length + 1; return Math.max(0, n); }
  text(t, x, y, v = 1, own = false) { if (x === null) x = Math.floor((64 - this.width(t, own)) / 2); for (const c of t) { if (c !== ' ') this.put(Fis.g(c, own), x, y, v); x += c === ' ' ? 6 : Fis.g(c, own)[0].length + 1; } return x; }
  big(t, end, y) { // rechtsbündig: Ziffern im 8er-, Punkte im 4er-Schritt; end = erste freie Zelle
    for (let i = t.length - 1; i >= 0; i--) { const c = t[i], n = '.,:'.includes(c), g = G9[c === ',' ? '.' : c]; end -= n ? 4 : 8; if (g) this.put(g, end, y); else if (c !== ' ') this.put(Fis.g(c), end, y + 2); } return end; }
  mini(t, x, y) { for (const c of t) { const g = MINI[c]; if (g) { this.put(g, x, y); x += g[0].length + 1; } } }
  miniW(t) { let n = -1; for (const c of t) if (MINI[c]) n += MINI[c][0].length + 1; return n; }
  unit(u) { // Einheiten wie im Original als kleiner Bruch
    const frac = (a, b, w) => { this.rect(40, 63, w, 1); this.mini(a, 40 + Math.floor((w - this.miniW(a)) / 2), 58); this.mini(b, 40 + Math.ceil((w - this.miniW(b)) / 2), 65); };
    const k = u.toLowerCase().replace(/\s/g, '');
    if (k === 'l/100km') frac('L', '100km', 20); else if (k === 'l/h') frac('L', 'h', 11); else if (k === 'km/h') frac('km', 'h', 13);
    else if (['km', 'h', 'mpg', 'mph', 'mls'].includes(k)) this.mini(k.replace('mls', 'mLs'), 40, 64); else this.text(u, 40, 61); }
  hex(d, y) { for (let i = 0; i < d.length; i++) { const v = parseInt(d[i], 16); for (let k = 0; k < 4; k++) if (v >> (3 - k) & 1) this.px(i % 16 * 4 + k, y + (i >> 4)); } }
  topIcon(n, phase) { if (n === 'washer') { this.put(WASH, 23, 8); for (const y of [6, 9, 12, 15]) this.rect(31, y, 2, 1); for (const d of DROPS[phase]) this.rect(...d); } else if (n === 'fuel' || n === 'pads') this.hex(ICON[n], 0); }
  icon(name) {
    if (ICON[name]) { const d = ICON[name]; return this.hex(Array.isArray(d) ? d[this.phase] : d, 26); }
    if (!Object.hasOwn(SYM, name)) return;
    if (!this.icons[name]) { const c = document.createElement('canvas'); c.width = 64; c.height = 48; const g = c.getContext('2d', { willReadFrequently: true });
      g.translate(32, 24); g.scale(.46, .46); g.fillStyle = g.strokeStyle = '#fff'; g.lineJoin = 'round'; SYM[name](g); this.icons[name] = g.getImageData(0, 0, 64, 48).data; }
    const d = this.icons[name]; for (let i = 0; i < 64 * 48; i++) if (d[i * 4 + 3] > 120) this.px(i % 64, 26 + (i / 64 | 0));
  }
  car(open, y0) { const o = new Set(open || []); // Draufsicht mit offenen Türen
    const ln = (x0, y0, x1, y1) => { const n = Math.max(Math.abs(x1 - x0), Math.abs(y1 - y0)); for (let i = 0; i <= n; i++) this.px(Math.round(x0 + (x1 - x0) * i / n), Math.round(y0 + (y1 - y0) * i / n)); };
    const t = y0 + 5; ln(27, t, 36, t); ln(27, t, 23, t + 4); ln(36, t, 40, t + 4); ln(23, t + 4, 23, t + 36); ln(40, t + 4, 40, t + 36); ln(23, t + 36, 25, t + 38); ln(40, t + 36, 38, t + 38); ln(25, t + 38, 38, t + 38);
    ln(26, t + 13, 37, t + 13); ln(26, t + 13, 24, t + 10); ln(37, t + 13, 39, t + 10); ln(24, t + 10, 39, t + 10); ln(26, t + 32, 37, t + 32); ln(26, t + 13, 26, t + 32); ln(37, t + 13, 37, t + 32);
    const d = (k, x, y, s) => { if (o.has(k)) for (let i = 0; i < 2; i++) ln(x, y + i, x + 11 * s, y + 7 + i); };
    d('fl', 22, t + 12, -1); d('fr', 41, t + 12, 1); d('rl', 22, t + 23, -1); d('rr', 41, t + 23, 1);
    if (o.has('hood')) this.rect(25, t + 2, 14, 7); if (o.has('trunk')) this.rect(26, t + 34, 12, 8); }
  render(f, phase = 0) {
    this.phase = phase;
    this.b.fill(0);
    if (f.bitmap) { // 704 Byte, Base64, zeilenweise, MSB = links
      let s = ''; try { s = atob(f.bitmap); } catch (e) { /* ungültig: leer lassen */ }
      for (let i = 0; i < Math.min(704, s.length); i++) for (let k = 0; k < 8; k++) if (s.charCodeAt(i) >> (7 - k) & 1) this.px(i % 8 * 8 + k, i / 8 | 0);
      return this.b;
    }
    const top = (f.top || []).filter(x => x != null).map(String), m = f.mid || {}, g = f.gear || {};
    const own = f.topColor === 'gelb', msg = m.type === 'text';   // gelbe Meldungen: 9 statt 10 Zeilen Abstand
    if (f.topIcon) this.topIcon(f.topIcon, phase); else { this.text(top[0] || '', null, msg ? 4 : 3, 1, own); this.text(top[1] || '', null, msg ? 14 : own ? 12 : 13, 1, own); }
    if (m.type !== 'text') this.rect(0, 25, 64, 1); this.rect(0, 75, 64, 1);
    if (m.type === 'icon') this.icon(m.icon);
    else if (m.type === 'doors') this.car(m.open, 27);
    else if (m.type === 'text') { const l = (m.lines || []).slice(0, 5); l.forEach((t, i) => this.text(String(t), null, 27 + (5 - l.length) * 5 + i * 10)); }
    else { // Bordcomputer
      if (m.tempText) this.text(String(m.tempText), null, 34);
      else { const t = m.temp == null ? '--.-' : (+m.temp < 0 ? '-' : '+') + Math.abs(+m.temp).toFixed(1); this.big(t + '°C', 62, 32); }
      this.rect(0, 50, 64, 1);
      if (Array.isArray(m.bcLines) && m.bcLines.length) {
        this.text(String(m.bcLines[0] || ''), null, 54);
        this.text(String(m.bcLines[1] || ''), null, 65);
      } else {
        this.big(String(m.value ?? ''), 40, 59); if (m.avg) this.put(MINI['Ø'], 4, 61); if (m.unit) this.unit(String(m.unit));
      }
    }
    if (g.text) this.text(String(g.text), null, 79);
    else {
      [...String(g.list || '')].slice(0, 6).forEach((c, i) => { const x = 8 + 9 * i, q = Fis.g(c), w = q[0].length, o = Math.floor((5 - w) / 2);
        if (i === g.active) { this.rect(x - 2, 77, 9, 11); this.put([0, 1, 2, 2, 3, 4, 5, 5, 6].map(k => q[k]), x + o, 78, 0); } else this.put(q, x + o, 79); });
      if (g.num != null && g.num !== '') this.text(String(g.num).slice(0, 1), 51, 79);
    }
    return this.b;
  }
}
/* 7-Segment-Belegung der kleinen Displays: a b c d e f g (inkl. A2-65C02-Codes A, E, F, P) */
const SEG = { '0': 'abcdef', '1': 'bc', '2': 'abged', '3': 'abgcd', '4': 'fgbc', '5': 'afgcd', '6': 'afgedc', '7': 'abc', '8': 'abcdefg', '9': 'abfgcd', '-': 'g', 'A': 'abcefg', 'E': 'afged', 'F': 'afge', 'P': 'abefg' };

/* ---------- Zeichenflächen ---------- */
const canvas = (w, h) => { const c = document.createElement('canvas'); c.width = w; c.height = h; return c; };
const tex = (c, srgb = true) => { const t = new THREE.CanvasTexture(c); if (srgb) t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8; return t; };

function dialCanvas(rMM, px, face, col, paint) { // liefert [Grundfläche, Leuchtdruck]
  const s = px / (2 * rMM), out = [];
  for (const lit of [false, true]) {
    const c = canvas(px, px), g = c.getContext('2d');
    if (lit) { g.fillStyle = '#000'; g.fillRect(0, 0, px, px); }
    else { const q = g.createRadialGradient(px / 2, px / 2, px * .3, px / 2, px / 2, px / 2); face.forEach((f, i) => q.addColorStop([0, .8, 1][i], f)); g.fillStyle = q; g.fillRect(0, 0, px, px); }
    g.translate(px / 2, px / 2); g.scale(s, s); paint(g, lit ? [col, '#ff7a1a'] : ['#cdccc6', '#c4432f']   /* roter Druck leuchtet nachts orange */, lit); out.push(c);
  }
  return out;
}
const tick = (g, a, r0, r1, w, col) => { g.save(); g.rotate(a * RAD); g.fillStyle = col; g.fillRect(-w / 2, -r1, w, r1 - r0); g.restore(); };
const label = (g, t, a, rOut, h, col) => { // h = Ziffernhöhe in mm
  const px = h / .69; g.font = font(100); const w = g.measureText(t).width / 100 * px, s = Math.sin(a * RAD), c = Math.cos(a * RAD), e = Math.abs(s) * w / 2 + Math.abs(c) * h / 2, r = rOut - e;
  text(g, t, s * r, -c * r, h, col); };
const text = (g, t, x, y, h, col, k = 1) => { g.save(); g.translate(x, y); const z = h / .69 / 100; g.scale(z * k, z); g.font = font(100); g.textAlign = 'center'; g.textBaseline = 'alphabetic'; g.fillStyle = col; g.fillText(t, 0, 34.5); g.restore(); };
const sym = (g, n, x, y, mm, col) => { g.save(); g.translate(x, y); g.scale(mm / 100, mm / 100); g.fillStyle = g.strokeStyle = col; SYM[n](g); g.restore(); };

/* 7-Segment-LCD */
const SEGPOLY = (g, x, y, w, h, t, on, off, ch) => {
  const s = SEG[ch] || '', m = h / 2, k = t * .18, q = (id, p) => { g.fillStyle = s.includes(id) ? on : off; P(g, ...p.map(a => [x + a[0], y + a[1]])); };
  q('a', [[k, 0], [w - k, 0], [w - t, t], [t, t]]); q('d', [[t, h - t], [w - t, h - t], [w - k, h], [k, h]]);
  q('g', [[t * .6, m], [t, m - t / 2], [w - t, m - t / 2], [w - t * .6, m], [w - t, m + t / 2], [t, m + t / 2]]);
  q('f', [[0, k], [t, t + k], [t, m - t / 2 - k], [t * .45, m - k], [0, m - k * 2]]); q('e', [[0, m + k * 2], [t * .45, m + k], [t, m + t / 2 + k], [t, h - t - k], [0, h - k]]);
  q('b', [[w, k], [w - t, t + k], [w - t, m - t / 2 - k], [w - t * .45, m - k], [w, m - k * 2]]); q('c', [[w, m + k * 2], [w - t * .45, m + k], [w - t, m + t / 2 + k], [w - t, h - t - k], [w, h - k]]);
};
function lcdPaint(g, W, H, rows, km) { // Maße aus dem Foto: Punkt sitzt zwischen den Ziffern
  g.fillStyle = '#0a0203'; g.fillRect(0, 0, W, H); const bg = g.createRadialGradient(W * .55, H * .55, 20, W * .55, H * .55, W * .62); bg.addColorStop(0, '#5a070c'); bg.addColorStop(1, '#2c0407');
  g.fillStyle = bg; g.beginPath(); g.roundRect(3, 3, W - 6, H - 6, 16); g.fill(); const on = '#ff4a36', off = '#560a0e';
  for (const r of rows) { let x = r.x; const t = r.h * .14;
    for (let i = r.t.length - 1; i >= 0; i--) { const c = r.t[i]; g.fillStyle = on;
      if (c === '.') { x -= r.dot; g.fillRect(x + r.gap + (r.dot - r.gap - t * 1.15) * .5, r.y + r.h - t * 1.15, t * 1.15, t * 1.15); continue; }
      if (c === ':') { const cx = x + r.gap - (r.col + r.gap) / 2 - t * .6; x -= r.col; g.fillRect(cx, r.y + r.h * .3, t * 1.2, t * 1.2); g.fillRect(cx, r.y + r.h * .54, t * 1.2, t * 1.2); continue; }
      if (c === ' ') { x -= r.w + r.gap; continue; }
      x -= r.w; SEGPOLY(g, x, r.y, r.w, r.h, t, on, off, c); x -= r.gap; } }
  if (km) { g.font = font(km === 'km' ? 46 : 38); g.fillStyle = on; g.textAlign = 'left'; g.textBaseline = 'alphabetic'; g.fillText(km, 14, 98); }
}

/* ---------- Hauptklasse ---------- */
class A2Cluster {
  static async create(opt = {}) {
    if (window.A2_FONT && document.fonts) try { const f = new FontFace('A2Skala', `url(${window.A2_FONT})`); await f.load(); document.fonts.add(f); } catch (e) { console.warn('Skalenschrift nicht geladen, nutze Ersatzschrift', e); }
    return new A2Cluster(opt);
  }
  constructor(opt) {
    this.group = new THREE.Group(); this.group.name = 'A2_Kombiinstrument';
    this.nodes = {}; this.lamps = {}; this.mats = []; this.fis = new Fis(); this.ndl = {}; this._k = {};
    this.state = { variant: 'tdi', dial: 'auto', look: 'standard', ring: 'auto', ignition: true, speed: 0, rpm: 0, coolant: 60, fuel: .5,
      time: '12:00', date: '1.01.2000', trip: 0, tripText: null, odo: 0, instant: false, rawLight: false, ratios: null,
      lamps: Object.fromEntries(Object.keys(LAMPS).map(k => [k, false])),
      light: { master: 1, scale: .8, needles: .9, fis: 1, lcd: 1, lamps: 1, ambient: .6, scaleColor: '#f4f1ea' },
      fis: { top: ['', ''], topIcon: null, warn: [], warnTime: 2, autoWarn: false, topColor: 'rot', mid: { type: 'bc', temp: 20, value: '5.4', unit: 'l/100km', avg: false }, midColor: 'rot', gear: { list: '', active: 0, num: '' }, bitmap: null } };
    this._build(); this.set(opt); this._dials(); this.update(10);
  }
  _mat(o) { const m = new THREE.MeshStandardMaterial(o); this.mats.push(m); return m; }
  _add(name, geo, mat, x = 0, y = 0, z = 0, parent = this.group) { const m = new THREE.Mesh(geo, mat); m.name = name; m.position.set(x, y, z); parent.add(m); this.nodes[name] = m; return m; }
  _build() {
    const V = (r, z) => new THREE.Vector2(r, z), g = this.group;
    // Blende
    const sh = new THREE.Shape(); sh.moveTo(0, -67); sh.bezierCurveTo(38, -67.5, 62, -77, 86, -77); sh.bezierCurveTo(122, -77, 141, -52, 149, -6); sh.bezierCurveTo(151, 20, 143, 38, 129, 48);
    sh.bezierCurveTo(96, 74, 48, 86.5, 0, 86.5); sh.bezierCurveTo(-48, 86.5, -96, 74, -129, 48); sh.bezierCurveTo(-143, 38, -151, 20, -149, -6); sh.bezierCurveTo(-141, -52, -122, -77, -86, -77); sh.bezierCurveTo(-62, -77, -38, -67.5, 0, -67);
    const hole = (x, y, r) => { const p = new THREE.Path(); p.absarc(x, y, r, 0, Math.PI * 2, true); sh.holes.push(p); };
    hole(...HUB.l, 53.5); hole(...HUB.r, 53.5); hole(...HUB.temp, 17.8); hole(...HUB.fuel, 17.8); hole(-45.3, -49.5, 4.6); hole(45.3, -49.5, 4.6);
    { const p = new THREE.Path(), w = 22.3, t = 19.7, b = -44.3, r = 1.6; p.moveTo(-w + r, t); p.lineTo(-w, t - r); p.lineTo(-w, b + r); p.lineTo(-w + r, b); p.lineTo(w - r, b); p.lineTo(w, b + r); p.lineTo(w, t - r); p.lineTo(w - r, t); p.closePath(); sh.holes.push(p); }
    const n = canvas(256, 256), nc = n.getContext('2d'), id = nc.createImageData(256, 256); let seed = 7; for (let i = 0; i < 65536; i++) { seed = seed * 16807 % 2147483647; const v = 110 + seed % 70; id.data.set([v, v, v, 255], i * 4); } nc.putImageData(id, 0, 0);
    const nt = tex(n, false); nt.wrapS = nt.wrapT = THREE.RepeatWrapping; nt.repeat.set(1 / 18, 1 / 18);
    this._add('Blende', new THREE.ExtrudeGeometry(sh, { depth: 4, bevelEnabled: true, bevelThickness: 1, bevelSize: .8, bevelSegments: 3, curveSegments: 72 }), this._mat({ color: '#1b1c1e', roughness: .72, bumpMap: nt, bumpScale: .35 }), 0, 0, -5);
    this._housing(sh);
    // Ringe, Tuben, Gläser
    const alu = this.ringM = this._mat({ color: '#e4e6e8', metalness: .8, roughness: .36 }), dark = this._mat({ color: '#0c0c0d', roughness: .7, side: THREE.DoubleSide }); dark.userData.env = .3;
    const glass = this._mat({ color: '#ffffff', roughness: .04, metalness: 0, transparent: true, opacity: .045, depthWrite: false });
    const ring = (nm, [x, y], R, w, zd, h) => { // h = Höhe der Ringflanke über der Blende
      const r = R - w, pts = [V(R, -.5), V(R + .1, 1.2), V(R - w * .12, 2.6), V(R - w * .35, 3.3), V(R - w * .62, 3), V(r + w * .1, 1.7), V(r, .2), V(r - .25, -1.6)];
      const c = new THREE.SplineCurve(pts).getPoints(28), rg = this._add('Ring_' + nm, new THREE.LatheGeometry(c, 128), alu, x, y, h); rg.rotation.x = Math.PI / 2;
      const kr = this._add('Kragen_' + nm, new THREE.LatheGeometry([V(R + 1.1, -.5), V(R + .8, h * .5), V(R + .5, h - .3), V(R + .1, h + .5)], 96), alu, x, y, 0); kr.rotation.x = Math.PI / 2;
      const tb = this._add('Tubus_' + nm, new THREE.LatheGeometry([V(r - .3, h - 1.7), V(r - .9, zd)], 96), dark, x, y, 0); tb.rotation.x = Math.PI / 2;
      this._add('Glas_' + nm, new THREE.CircleGeometry(r - .35, 64), glass, x, y, h - 1.2).renderOrder = 5; };
    ring('Drehzahl', HUB.l, 57, 4.7, -13, 4.4); ring('Tempo', HUB.r, 57, 4.7, -13, 4.4); ring('Temperatur', HUB.temp, 19.5, 2.4, -13, 4.4); ring('Tank', HUB.fuel, 19.5, 2.4, -13, 4.4);
    // Zifferblätter (Texturen folgen in _dials)
    const face = (nm, [x, y], r, z) => { const m = this._mat({ color: '#fff', roughness: .8, emissive: '#fff', emissiveIntensity: .5 }); this._add('Skala_' + nm, new THREE.CircleGeometry(r, 96), m, x, y, z); return m; };
    this.scaleM = [face('Drehzahl', HUB.l, 52, DIAL), face('Tempo', HUB.r, 52, DIAL), face('Temperatur', HUB.temp, 17.4, DIAL), face('Tank', HUB.fuel, 17.4, DIAL)];
    // Zeiger
    const nc2 = canvas(4, 128), ng = nc2.getContext('2d'), nq = ng.createLinearGradient(0, 128, 0, 0);   // Licht kommt aus der Nabe: innen heller und oranger
    nq.addColorStop(0, '#ff9468'); nq.addColorStop(.3, '#ff6146'); nq.addColorStop(.7, '#ff4636'); nq.addColorStop(1, '#f2382e'); ng.fillStyle = nq; ng.fillRect(0, 0, 4, 128);
    this.ndlM = this._mat({ color: '#d8331f', roughness: .5, emissive: '#fff', emissiveMap: tex(nc2), emissiveIntensity: .8 });
    const hubM = this.hubM = this._mat({ color: '#26282a', roughness: .62 }), knobM = this._mat({ color: '#1f2123', roughness: .6 }), hc = canvas(64, 256), hg = hc.getContext('2d'); hg.filter = 'blur(9px)'; hg.fillStyle = '#ff3018'; hg.fillRect(26, 20, 12, 216);
    this.haloM = new THREE.MeshBasicMaterial({ map: tex(hc), transparent: true, opacity: .4, blending: THREE.AdditiveBlending, depthWrite: false });
    const needle = (key, nm, [x, y], len, r0, w0, w1, z, rh) => {
      const p = new THREE.Group(); p.name = 'Zeiger_' + nm; p.position.set(x, y, z); g.add(p); this.nodes[p.name] = p;
      const s = new THREE.Shape(); s.moveTo(-w0 / 2, r0); s.lineTo(-w1 / 2, len); s.lineTo(w1 / 2, len); s.lineTo(w0 / 2, r0); s.closePath();
      const ng3 = new THREE.ExtrudeGeometry(s, { depth: .7, bevelEnabled: true, bevelThickness: .35, bevelSize: .25, bevelSegments: 2 }), ps = ng3.attributes.position, uv = ng3.attributes.uv;
      for (let i = 0; i < ps.count; i++) uv.setXY(i, .5, Math.min(1, Math.max(0, (ps.getY(i) - r0) / (len - r0))));
      this._add('Nadel_' + nm, ng3, this.ndlM, 0, 0, 0, p);
      const h = this._add('Halo_' + nm, new THREE.PlaneGeometry(w0 * 3.2, len), this.haloM, 0, (len + r0) / 2, -1.6, p); h.renderOrder = 2;
      const cap = this._add('Nabe_' + nm, new THREE.LatheGeometry([V(rh, -4.4), V(rh, 1.7), V(rh - .5, 2.3), V(0, 2.45)], 48), hubM, 0, 0, 0, p); cap.rotation.x = Math.PI / 2;
      this._add('Nase_' + nm, new THREE.BoxGeometry(rh * .4, rh * .5, 2), hubM, 0, -rh * 1.18, 0, p);
      this.ndl[key] = { obj: p, a: REST, v: 0, t: REST }; };
    needle('rpm', 'Drehzahl', HUB.l, 44.5, 6.5, 4.4, 1.3, DIAL + 4, 7.6); needle('speed', 'Tempo', HUB.r, 44.5, 6.5, 4.4, 1.3, DIAL + 4, 7.6);
    needle('coolant', 'Temperatur', [HUB.temp[0], HUB.temp[1] + SMALL_OFF], 18.6, 3.8, 2.3, 1, DIAL + 2, 4.2); needle('fuel', 'Tank', [HUB.fuel[0], HUB.fuel[1] + SMALL_OFF], 18.6, 3.8, 2.3, 1, DIAL + 2, 4.2);
    // LCDs
    const lcd = (nm, x, y) => { const c = canvas(512, 220), t = tex(c), m = this._mat({ color: '#121011', roughness: .3, emissive: '#fff', emissiveMap: t, emissiveIntensity: 1 }); this._add('LCD_' + nm, new THREE.PlaneGeometry(33, 14.2), m, x, y, DIAL + .2); return { c, t, m }; };
    this.lcdL = lcd('Uhr', HUB.l[0] + 3.4, HUB.l[1] - 32); this.lcdR = lcd('Kilometer', HUB.r[0] - 3.4, HUB.r[1] - 32);
    // FIS
    { const c = canvas(1024, 1470), t = tex(c), m = this._mat({ color: '#fff', roughness: .25, map: tex(this._fisBase()), emissive: '#fff', emissiveMap: t, emissiveIntensity: 1 }); this.fisD = { c, t, m }; this._add('FIS', new THREE.PlaneGeometry(44.6, 64), m, 0, -12.3, DIAL + 8); }
    // Rückstell-/Stellknöpfe
    for (const [nm, x] of [['Uhr', -45.3], ['Tageskm', 45.3]]) { const k = this._add('Knopf_' + nm, new THREE.LatheGeometry([V(0, 20.2), V(1.7, 20.2), V(2.5, 19.4), V(2.6, 10), V(2.2, 9), V(2.2, -38)], 24), knobM, x, -49.5, FRONT(-49.5) - 1); k.rotation.x = Math.PI / 2;
      for (let i = 0; i < 6; i++) { const a = i * 60 * RAD, r = new THREE.Mesh(new THREE.BoxGeometry(.7, 8.5, .7), knobM); r.position.set(Math.cos(a) * 2.6, 14.8, Math.sin(a) * 2.6); k.add(r); }
      this._add('Knopfgrund_' + nm, new THREE.CircleGeometry(5.6, 32), dark, x, -49.5, FRONT(-49.5) - 7).rotation.x = Math.atan(SLOPE(-49.5)); }
    // Kontrollleuchten
    for (const [k, [col, where, x, y, mm]] of Object.entries(LAMPS)) {
      const c = canvas(256, 256), q = c.getContext('2d'); q.translate(128, 128); q.scale(1.6, 1.6); q.fillStyle = q.strokeStyle = col; q.shadowColor = col; q.shadowBlur = 16; SYM[k](q); q.shadowBlur = 0; SYM[k](q);
      if (where !== 'f') { q.save(); q.globalCompositeOperation = 'source-atop'; q.globalAlpha = .1; q.strokeStyle = q.fillStyle = '#fff'; SYM[k](q); q.restore(); }
      const t = tex(c), m = new THREE.MeshStandardMaterial({ map: t, transparent: true, depthWrite: false, roughness: .7, emissive: '#fff', emissiveMap: t, emissiveIntensity: 1 }); this.mats.push(m);
      const o = where === 'f' ? [0, 0, .25] : [...HUB[where], DIAL + .25], mesh = this._add('Lampe_' + k, new THREE.PlaneGeometry(mm * 1.6, mm * 1.6), m, o[0] + x, o[1] + y, o[2]); mesh.renderOrder = 3;
      this.lamps[k] = { m, mesh, ghost: where === 'f', on: 0 }; }
    this._warp(Object.keys(this.nodes).filter(n => /^(Ring|Kragen|Tubus|Glas)_(?!aussen|_)/.test(n) || /^Lampe_(blink|highbeam)/.test(n)));
  }
  /* Rückgehäuse nach Fotos: Rand, Tuben, Rahmen, Platine, Rückdeckel mit Steckern, Halter. Maße in mm, Tiefen aus Fotos berechnet bzw. geschätzt */
  _housing(sh) {
    const pts = sh.getPoints(48), off = d => pts.map(p => { const l = p.length(); return p.clone().multiplyScalar((l + d) / l); }), ex = (s, depth, b = 0) => new THREE.ExtrudeGeometry(s, { depth, bevelEnabled: b > 0, bevelThickness: b, bevelSize: b * .7, bevelSegments: 2, curveSegments: 24 });
    const blk = this._mat({ color: '#17181a', roughness: .74 }), rear = this._mat({ color: '#25272a', roughness: .8 }), hole = this._mat({ color: '#050506', roughness: .9 }), brass = this._mat({ color: '#c7a24a', metalness: .9, roughness: .35 });
    const box = (n, w, h, d, m, x, y, z, rz = 0) => { const o = this._add(n, new THREE.BoxGeometry(w, h, d), m, x, y, z); o.rotation.z = rz; return o; };
    const rim = new THREE.Shape(off(2.6)); rim.holes.push(new THREE.Path(off(.9).reverse())); this._add('Rand', ex(rim, 4.5, .7), blk, 0, 0, -6.5);
    const PCB = -37, lid = y => Math.min(-12, FRONT(y) - 4.5), circ = (x, y, q) => { const h = new THREE.Path(); h.absarc(x, y, q, 0, Math.PI * 2, true); return h; }, rect = (x0, y0, x1, y1, C = THREE.Path) => { const h = new C(); h.moveTo(x0, y0); h.lineTo(x0, y1); h.lineTo(x1, y1); h.lineTo(x1, y0); h.closePath(); return h; };
    // Rahmen: oben und seitlich bis an die Blende geschlossen, unten offen mit sichtbaren Tuben
    const wall = new THREE.Shape(off(-6)); wall.holes.push(new THREE.Path(off(-8.4).reverse())); this._add('Rahmen', ex(wall, 1), blk);
    this._warp(['Rahmen'], (y, z) => z > .5 ? lid(y) : PCB, true);
    const deck = new THREE.Shape(off(-6.4)); deck.holes.push(circ(...HUB.l, 53.8), circ(...HUB.r, 53.8), circ(...HUB.temp, 18), circ(...HUB.fuel, 18), rect(-23.4, -45.6, 23.4, 21)); this._add('Rahmen_Deckel', ex(deck, 1), blk); this._warp(['Rahmen_Deckel'], (y, z) => lid(y) - (z > .5 ? 0 : 1.2), true);
    for (const k of ['l', 'r']) { const c = this._add('Tubus_aussen_' + k, new THREE.CylinderGeometry(54.6, 54.6, 1, 72, 1, true), blk, HUB[k][0], HUB[k][1], .5); c.rotation.x = Math.PI / 2; }
    this._warp(['Tubus_aussen_l', 'Tubus_aussen_r'], (y, z) => z > .5 ? FRONT(y) - 3 : lid(y) - 3);
    const kast = rect(31, -61, -31, 23.5, THREE.Shape); kast.holes.push(rect(-22.4, -44.4, 22.4, 19.8)); const fach = this._mat({ color: '#0f1011', roughness: .6 }); fach.userData.env = .15; this._add('FIS_Kasten', ex(kast, 1), fach); this._warp(['FIS_Kasten'], (y, z) => z > .5 ? FRONT(y) - 3 : DIAL + 6, true);
    for (const x of [-43, 43]) this._add('Nische_' + (x < 0 ? 'l' : 'r'), ex(rect(x - 11, -62, x + 11, -50, THREE.Shape), 1), rear);
    this._warp(['Nische_l', 'Nische_r'], (y, z) => z > .5 ? FRONT(y) - 4 : -14, true);
    this._add('Platine', ex(new THREE.Shape(off(-5)), 1.4), this._mat({ color: '#aeb08c', roughness: .7 }), 0, 0, PCB - 1.4);
    this._add('Rueckdeckel', ex(new THREE.Shape(off(-7)), 21, .8), rear, 0, 0, PCB - 22.8);
    // Randteile entlang der Kontur: [Punkt, Tangente, Normale]
    const o7 = off(-7), at = (x, y) => { let b = 0, q = 1e9; o7.forEach((p, i) => { const e = Math.hypot(p.x - x, p.y - y); if (e < q) { q = e; b = i; } }); const p = o7[b], a = o7[Math.max(0, b - 1)], c = o7[Math.min(o7.length - 1, b + 1)]; return [p, Math.atan2(c.y - a.y, c.x - a.x)]; };
    const teeth = []; let acc = 0; for (let i = 1; i < o7.length; i++) { const a = o7[i - 1], b = o7[i], d = a.distanceTo(b); let q = 10.6 - acc; for (; q <= d; q += 10.6) { const x = a.x + (b.x - a.x) * q / d, y = a.y + (b.y - a.y) * q / d, tx = (b.x - a.x) / d, ty = (b.y - a.y) / d, s = ty * x - tx * y > 0 ? 1 : -1, U = (u, v) => new THREE.Vector2(x + tx * u + ty * s * v, y + ty * u - tx * s * v);
        if (y > 4 && Math.abs(x) > 16) teeth.push(new THREE.Shape([U(-2.9, -2), U(2.9, -2), U(2.8, 2.9), U(-2.8, 2.9)])); } acc = d - (q - 10.6); }
    this._add('Kuehlrippen', ex(teeth, 15), rear, 0, 0, PCB - 25.5);
    for (const [x, y] of [[-112, 60], [-52, 80], [52, 80], [112, 60], [-66, -70], [66, -70], [-145, -8], [145, -8]]) { const [p, a] = at(x, y), g1 = new THREE.Shape(); g1.moveTo(-6.5, -8); g1.lineTo(6.5, -8); g1.lineTo(6.5, 8); g1.lineTo(-6.5, 8); g1.closePath(); const h = new THREE.Path(); h.moveTo(-3.6, -4); h.lineTo(-3.6, 4); h.lineTo(3.6, 4); h.lineTo(3.6, -4); h.closePath(); g1.holes.push(h);
      const e = ex(g1, 2.4); e.rotateX(Math.PI / 2); e.rotateZ(a); const m = this._add('Rastlasche', e, blk, p.x, p.y, PCB - 1.5); const l = Math.hypot(p.x, p.y); m.position.x += p.x / l * 1.2; m.position.y += p.y / l * 1.2; if (Math.sin(a) * p.x - Math.cos(a) * p.y < 0) m.position.z += 0; }
    for (let i = 0; i < 5; i++) box('Schlitz', 4.6, 3, 15, hole, -18 + i * 9.4, -60.4, PCB - 16);
    // Halter oben: liegt flach auf dem Gehäuse, ragt nach hinten heraus, Loch zeigt nach oben. Zapfen am Rand, Füße unten
    { const s = new THREE.Shape([[-22, 21], [22, 21], [11.5, 46], [13, 53], [13, 74], [8, 79], [-8, 79], [-13, 74], [-13, 53], [-11.5, 46]].map(q => new THREE.Vector2(...q))); s.holes.push(circ(0, 68, 4)); const pl = ex(s, 3, .3); pl.rotateX(-Math.PI / 2); this._add('Halter_oben', pl, blk, 0, 79.5, -5);
      const V = (a, b) => new THREE.Vector2(a, b); this._add('Buchse', new THREE.LatheGeometry([V(3, -2.4), V(5.6, -2.4), V(5.6, 2.4), V(3, 2.4), V(3, -2.4)], 32), brass, 0, 81, -73);
      for (const x of [-13, -4.5, 4.5, 13]) { const b = box('Halter_Rippe', 1.8, 6, 30, blk, x * .8, 85, -42); b.rotation.y = x * .009; }
      const pin = new THREE.Shape(); pin.moveTo(-2.6, 0); pin.lineTo(-2.2, 6); pin.quadraticCurveTo(0, 8.6, 2.2, 6); pin.lineTo(2.6, 0); pin.closePath(); this._add('Zapfen', ex(pin, 3, .4), blk, 0, 87, -7); }
    for (const x of [-98, 98]) { box('Fuss', 30, 26, 3, blk, x, -70, 12.5); for (const d of [-14, 14]) box('Fuss_Wange', 2, 26, 11, blk, x + d, -70, 8); }
    box('Klammer', 11, 13, 4.6, brass, -98, -78, 12.5); this._add('Klammer_Loch', new THREE.CylinderGeometry(2.4, 2.4, 5.4, 20), hole, -98, -77, 12.5).rotation.x = Math.PI / 2;
    // Rückseite: Schlitze, Gitter, Aufkleber als Textur (Koordinaten in Rückansicht)
    const W = 292, H = 172, c = canvas(1460, 860), g = c.getContext('2d'); g.fillStyle = '#26282b'; g.fillRect(0, 0, 1460, 860); g.translate(730, 430); g.scale(5, -5);
    const X = p => (p - 870) / 4.65, Y = p => 79 - (p - 225) / 3.06, R = (x0, y0, x1, y1, col) => { g.fillStyle = col; g.fillRect(X(x0), Y(y1), X(x1) - X(x0), Y(y0) - Y(y1)); };
    for (const q of [[190, 360, 390, 690], [390, 520, 530, 690], [530, 390, 750, 690], [1345, 380, 1560, 640]]) R(...q, '#1c1e20');
    for (const q of [[372, 330, 526, 560], [560, 262, 934, 358]]) R(q[0] - 4, q[1] - 3, q[2] + 4, q[3] + 3, '#303337');
    R(376, 334, 522, 556, '#292b2f'); R(563, 262, 933, 358, '#9fabb8'); R(775, 262, 792, 358, '#b3bec9');
    R(378, 590, 706, 655, '#e6e6e2'); for (let i = 0; i < 46; i++) if ((i * 7) % 5 !== 1) R(400 + i * 5.8, 607, 402.6 + i * 5.8 + (i % 3) * .8, 632, '#2a2a2a');   // Etikett ohne echte Nummern
    const slot = (xs, y0, y1, w = 7) => xs.forEach(x => R(x - w / 2, y0, x + w / 2, y1, '#050506'));
    slot([785, 827, 870, 912, 955, 998], 435, 505); slot([802, 847, 893, 937, 982, 1027, 1160, 1210], 538, 610); slot([810, 930, 970], 350, 408); slot([1135, 1177, 1218, 1258, 1300], 385, 412); slot([1168, 1220], 440, 505); slot([1268, 1308, 1340], 480, 505); slot([437, 478, 518], 280, 308); slot([440, 483, 522], 340, 400); slot([422, 465], 468, 498);
    for (let i = -4; i <= 4; i++) for (let j = -4; j <= 4; j++) if (Math.hypot(i, j) < 4.4) { g.fillStyle = '#050506'; g.fillRect(X(1152) + i * 3.7 - 1.2, 53 + j * 3.7 - 1.2, 2.4, 2.4); }
    for (let i = 0; i < 5; i++) for (let j = 0; j < 5; j++) { g.fillStyle = '#050506'; g.fillRect(96 + i * 3.8, 37 + j * 4 - i * .9, 2.2, 2.4); }
    for (const [x, y, w] of [[455, 445], [867, 425, 1], [1277, 455], [970, 310]]) { if (w) { g.fillStyle = '#4a4e53'; g.beginPath(); g.arc(X(x), Y(y), 9.5, 0, 7); g.fill(); } g.fillStyle = '#0a0a0b'; g.beginPath(); g.arc(X(x), Y(y), 3.6, 0, 7); g.fill(); g.fillStyle = '#55595e'; g.beginPath(); g.arc(X(x), Y(y), 1.7, 0, 7); g.fill(); }
    const rg = new THREE.ShapeGeometry(new THREE.Shape(off(-7.4).map(p => new THREE.Vector2(-p.x, p.y)).reverse()), 24), ps = rg.attributes.position, uv = rg.attributes.uv; for (let i = 0; i < ps.count; i++) uv.setXY(i, ps.getX(i) / W + .5, ps.getY(i) / H + .5);
    this._add('Rueckseite', rg, this._mat({ map: tex(c), roughness: .78 }), 0, 0, PCB - 23.7).rotation.y = Math.PI;
    // Stecker (x in Fahrersicht)
    for (const [n, col, x, y, w, h, a] of [['gruen', '#2ea043', 127, -2, 19, 44, .17], ['grau', '#8b8e92', 49.5, -11, 17, 50, .06], ['blau', '#2456d8', -126, -7, 19, 44, -.17]]) {
      const m = this._mat({ color: col, roughness: .5 }), s = new THREE.Shape([[-w / 2, -h / 2], [w / 2, -h / 2], [w / 2, h / 2], [-w / 2, h / 2]].map(q => new THREE.Vector2(...q))), k = new THREE.Path([[-w / 2 + 2, -h / 2 + 2], [-w / 2 + 2, h / 2 - 2], [w / 2 - 2, h / 2 - 2], [w / 2 - 2, -h / 2 + 2]].map(q => new THREE.Vector2(...q))); s.holes.push(k);
      const e = this._add('Stecker_' + n, ex(s, 5), m, x, y, PCB - 28.4); e.rotation.z = -a; const f = new THREE.Mesh(new THREE.BoxGeometry(w - 3, h - 3, .4), hole); f.position.z = 4.4; e.add(f);
      const inn = new THREE.Mesh(new THREE.BoxGeometry(w * .34, h * .62, 3.6), m); inn.position.set(w * .1, 0, 2.6); e.add(inn); }
    box('Riegel', 13, 17, 5, blk, -44, 6, PCB - 26); const kn = this._add('Riegel_Knopf', new THREE.CylinderGeometry(6.5, 7.5, 6, 28), blk, -45, -14, PCB - 26.5); kn.rotation.x = Math.PI / 2;
    this._warp(['Blende', 'Rand', 'Zapfen']);
  }
  /* Frontteile auf das Frontprofil legen; große Dreiecke vorher teilen. fz(y, z) = neue Tiefe, flat = Normalen neu berechnen */
  _warp(names, fz = (y, z) => z < -12.5 ? DIAL : z + FRONT(y), flat = false) {
    for (const n of names) { const m = this.nodes[n]; m.updateMatrix(); let g = m.geometry.clone().applyMatrix4(m.matrix); g = g.index ? g.toNonIndexed() : g; m.position.set(0, 0, 0); m.rotation.set(0, 0, 0); m.updateMatrix();
      const P = g.attributes.position, N = g.attributes.normal, U = g.attributes.uv, tri = []; for (let i = 0; i < P.count; i += 3) tri.push([0, 1, 2].map(k => [P.getX(i + k), P.getY(i + k), P.getZ(i + k), N.getX(i + k), N.getY(i + k), N.getZ(i + k), U.getX(i + k), U.getY(i + k)]));
      const mid = (a, b) => a.map((v, i) => (v + b[i]) / 2), long = (a, b) => Math.abs(a[1] - b[1]) > 7, out = [];
      while (tri.length) { const [a, b, c] = tri.pop(), e = [long(a, b), long(b, c), long(c, a)], k = e.filter(Boolean).length; if (!k) { out.push(a, b, c); continue; }
        if (k === 3) { const x = mid(a, b), y = mid(b, c), z = mid(c, a); tri.push([a, x, z], [x, b, y], [z, y, c], [x, y, z]); }
        else { const [p, q, r, f] = e[0] && !e[2] ? [a, b, c, e[1]] : e[1] && !e[0] ? [b, c, a, e[2]] : [c, a, b, e[0]]; const x = mid(p, q); if (f) { const y = mid(q, r); tri.push([x, q, y], [p, x, y], [p, y, r]); } else tri.push([p, x, r], [x, q, r]); } }
      const pos = new Float32Array(out.length * 3), nor = new Float32Array(out.length * 3), uv = new Float32Array(out.length * 2);
      out.forEach((v, i) => { pos.set([v[0], v[1], fz(v[1], v[2])], i * 3); const d = [v[3], v[4] - (v[2] < -12.5 ? 0 : SLOPE(v[1])) * v[5], v[5]], l = Math.hypot(...d) || 1; nor.set(d.map(q => q / l), i * 3); uv.set([v[6], v[7]], i * 2); });
      m.geometry.dispose(); m.geometry = new THREE.BufferGeometry(); m.geometry.setAttribute('position', new THREE.BufferAttribute(pos, 3)); m.geometry.setAttribute('normal', new THREE.BufferAttribute(nor, 3)); m.geometry.setAttribute('uv', new THREE.BufferAttribute(uv, 2)); if (flat) m.geometry.computeVertexNormals(); }
  }
  _fisBase() { const c = canvas(64, 92), g = c.getContext('2d'); g.fillStyle = '#34352f'; g.fillRect(0, 0, 64, 92); g.fillStyle = '#2b2c28'; g.fillRect(0, 73, 64, 19); return c; }
  _dials() {
    const v = VARIANTS[this.state.variant], sp = this.speedo, big = v.rpmMax <= 5000;
    const ra = r => -126 + 252 * r / v.rpmMax;
    const L0 = LOOKS[this.state.look], F = L0.face, K = this.state.light.scaleColor, R0 = RINGS[this.state.ring === 'auto' ? L0.ring : this.state.ring];
    this.hubM.color.set(L0.hub); this.ringM.color.set(R0[0]); this.ringM.metalness = R0[1]; this.ringM.roughness = R0[2]; this.ringM.userData.env = R0[3]; this._k.amb = null;
    const cs = [
      dialCanvas(52, 1536, F, K, (g, [w, r]) => { for (let n = 0; n <= v.rpmMax; n += 200) if (n < v.red || n % 1000 === 0) { const M = n % 1000 === 0; tick(g, ra(n), M ? 42.6 : 44.2, 47, M ? 1.25 : .5, n >= v.red ? r : w); }
        for (let n = v.red; n <= v.rpmMax; n += 100) { const e = n > v.rpmMax - 200; tick(g, ra(n), e ? 42.6 : 44.2, 47, e ? 1.25 : .55, r); }
        for (let n = 1; n < v.rpmMax / 1000; n++) label(g, String(n), ra(n * 1000), 41.4, 6.1, n * 1000 >= v.red ? r : w);
        text(g, '1/min x 1000', 0, big ? -28.5 : -29.5, 2.5, w); }),
      dialCanvas(52, 1536, F, K, (g, [w, r]) => { if (sp.mph) { const am = n => -126 + 1.68 * n;
          for (let n = 0; n <= 150; n += 5) tick(g, am(n), n % 10 ? 44.6 : 42.8, 47, n % 10 ? .42 : 1.2, w);
          for (const [n, x, y] of sp.big) text(g, String(n), x, y, 4.4, w);
          for (let n = 0; n <= 240; n += 10) if (n !== 230) tick(g, am(n / MILE), 30.6, n % 30 ? 32.2 : 32.8, .5, r);
          for (const [n, x, y] of sp.sub) text(g, String(n), x, y, 2.7, r);
          text(g, 'km/h', -18.6, 14.3, 2.8, r); text(g, 'MPH', 24, 12.4, 3.5, w, .94); return; }
        for (let n = 0; n <= sp.max; n += n < 80 ? 5 : 10) { const M = sp.major(n), R = n === 30 || n === 50 || n === 130; tick(g, interp(sp.knots, n), M ? 42.6 : 44.4, 47, M ? 1.2 : .5, R ? r : w); }
        for (const n of sp.big) label(g, String(n), interp(sp.knots, n), 41.2, 4.8, w); for (const n of sp.small) label(g, String(n), interp(sp.knots, n), 41.2, n ? 2.8 : 2.4, w);
        text(g, 'km/h', 0, -29.8, 2.7, w); }),
      dialCanvas(17.4, 640, F, K, (g, [w]) => { g.save(); g.translate(0, -SMALL_OFF); for (let i = 0; i <= 6; i++) tick(g, -45 + 15 * i, i % 3 ? 17.2 : 16.4, 19.6, i % 3 ? .45 : .95, w); g.restore();
        text(g, '60', -9.6, .9, 3.1, w); text(g, '90', 0, -4.6, 3.1, w); text(g, '120', 9.6, .9, 3.1, w, .94); text(g, '°C', 9.2, 8, 3, w); sym(g, 'temp', -9, 8, 6.4, w); }),
      dialCanvas(17.4, 640, F, K, (g, [w, r]) => { g.save(); g.translate(0, -SMALL_OFF); for (const f of [0, .125, .25, .5, .75, 1]) { const M = f % .5 === 0; tick(g, -45 + 90 * f, M ? 16.4 : 17.2, 19.6, M ? .95 : .45, f < .2 ? r : w); } g.restore();
        text(g, 'R', -10, .9, 3.1, r); text(g, '1/2', 0, -4.6, 3.1, w); text(g, '1/1', 9.8, .9, 3.1, w); sym(g, 'fuel', -9.6, 8, 5.6, w); })
    ];
    cs.forEach(([a, b], i) => { const m = this.scaleM[i]; m.map?.dispose(); m.emissiveMap?.dispose(); m.map = tex(a); m.emissiveMap = tex(b); m.needsUpdate = true; });
    this._look = this._lk();
  }
  get speedo() { return DIALS[this.state.dial][1] || VARIANTS[this.state.variant].speed; }
  _lk() { const s = this.state; return [s.variant, s.dial, s.look, s.ring, s.light.scaleColor].join(); }
  /* Werte setzen – beliebige Teilmenge, unbekannte Schlüssel werden ignoriert und zurückgemeldet */
  set(p) {
    const s = this.state, bad = [];
    const num = (o, k, v, lo, hi) => { v = Number(v); if (Number.isFinite(v)) o[k] = Math.min(hi, Math.max(lo, v)); else bad.push(k); };
    for (const [k, v] of Object.entries(p || {})) {
      if (k === 'speed') num(s, k, v, 0, 400); else if (k === 'rpm') num(s, k, v, 0, 12000); else if (k === 'coolant') num(s, k, v, -50, 200); else if (k === 'fuel') num(s, k, v, 0, 1);
      else if (k === 'trip') { num(s, k, v, 0, 9999.9); s.tripText = null; } else if (k === 'odo') num(s, k, v, 0, 999999);
      else if (k === 'tripText') s.tripText = v == null ? null : String(v).slice(0, 6);
      else if (k === 'ratios') s.ratios = (v && typeof v === 'object') ? { ...v } : null;
      else if (k === 'time' || k === 'date') s[k] = String(v).slice(0, 10); else if (k === 'ignition' || k === 'instant' || k === 'rawLight') s[k] = !!v;
      else if (k === 'variant') { if (Object.hasOwn(VARIANTS, v)) { s.variant = v; } else bad.push(k); }
      else if (k === 'dial') { if (Object.hasOwn(DIALS, v)) s.dial = v; else bad.push(k); }
      else if (k === 'mph') num(s, 'speed', Number(v) * MILE, 0, 400);
      else if (k === 'look') { if (Object.hasOwn(LOOKS, v)) s.look = v; else bad.push(k); }
      else if (k === 'ring') { if (v === 'auto' || Object.hasOwn(RINGS, v)) s.ring = v; else bad.push(k); }
      else if (k === 'lamps' && v) for (const [n, on] of Object.entries(v)) { if (Object.hasOwn(LAMPS, n)) s.lamps[n] = !!on; else bad.push('lamps.' + n); }
      else if (k === 'light' && v) for (const [n, x] of Object.entries(v)) { if (n === 'scaleColor') { if (/^#[0-9a-f]{6}$/i.test(x)) s.light.scaleColor = x; else bad.push('light.' + n); } else if (Object.hasOwn(s.light, n)) num(s.light, n, x, 0, n === 'ambient' ? 2 : 1); else bad.push('light.' + n); }
      else if (k === 'fis' && v) for (const [n, x] of Object.entries(v)) {
        if (n === 'mid' || n === 'gear') s.fis[n] = x && (n === 'gear' || !x.type || x.type === s.fis.mid.type) ? { ...s.fis[n], ...x } : { ...(x || {}) };
        else if (n === 'topIcon') { if (x == null || x === '' || ['washer', 'fuel', 'pads'].includes(x)) s.fis.topIcon = x || null; else bad.push('fis.topIcon'); }
        else if (n === 'warn') { const l = Array.isArray(x) ? x : x ? [x] : []; for (const w of l) if (!Object.hasOwn(WARN, w)) bad.push('fis.warn.' + w); s.fis.warn = [...new Set(l.filter(w => Object.hasOwn(WARN, w)))]; }
        else if (n === 'warnTime') num(s.fis, n, x, .5, 60);
        else if (n === 'top') s.fis.top = Array.isArray(x) ? x.slice(0, 2) : [x]; else if (n in s.fis) s.fis[n] = x; else bad.push('fis.' + n); }
      else bad.push(k);
    }
    if (this._look && this._look !== this._lk()) this._dials();
    return bad;
  }
  get() { return JSON.parse(JSON.stringify(this.state)); }
  update(dt) {
    const s = this.state, on = s.ignition, l = s.light, M = on ? l.master : 0, v = VARIANTS[s.variant];
    // Zeiger: gedämpftes Schrittmotor-Verhalten (oder direkte 65C02-Schrittverhältnisse via s.ratios)
    const rr = s.ratios;
    const tg = rr ? {
      rpm: !on && (rr.rpm ?? 0) <= 0.001 ? REST : -126 + 252 * Math.min(1.12, Math.max(-0.04, rr.rpm ?? 0)),
      speed: !on && (rr.speed ?? 0) <= 0.001 ? REST : -126 + 252 * Math.min(1.12, Math.max(-0.04, rr.speed ?? 0)),
      coolant: !on && (rr.coolant ?? 0) <= 0.001 ? -47 : -45 + 90 * Math.min(1.12, Math.max(-0.04, rr.coolant ?? 0)),
      fuel: !on && (rr.fuel ?? 0) <= 0.001 ? -47 : -45 + 90 * Math.min(1.12, Math.max(-0.04, rr.fuel ?? 0))
    } : { rpm: !on || s.rpm < 40 ? REST : Math.min(128, -126 + 252 * s.rpm / v.rpmMax), speed: !on || s.speed < 1 ? REST : Math.min(128, interp(this.speedo.knots, s.speed)),
      coolant: on ? Math.min(46, Math.max(-47, (s.coolant - 90) * 1.5)) : -47, fuel: on ? Math.max(-47, -45 + 90 * s.fuel) : -47 };
    for (const k in tg) { const n = this.ndl[k]; n.t = tg[k];
      if (s.instant || dt > 1) { n.a = n.t; n.v = 0; } else { const w = k === 'coolant' || k === 'fuel' ? 5 : 16; let r = Math.min(dt, .1); while (r > 0) { const h = Math.min(r, 1 / 120); n.v += ((n.t - n.a) * w * w - 2 * w * n.v) * h; n.a += n.v * h; r -= h; } }
      n.obj.rotation.z = -n.a * RAD; }
    // Licht (im rawLight-Modus folgen Skalen & Nadeln direkt den 65C02-PWMs $1F50/$1F51 -> Goodbye-Fade-Out!)
    const gam = x => Math.pow(Math.max(0, x), 1.6), ML = s.rawLight ? l.master : M;
    for (const m of this.scaleM) m.emissiveIntensity = gam(l.scale * ML) * 1.05;
    this.ndlM.emissiveIntensity = gam(l.needles * ML) * 1.1; this.haloM.opacity = gam(l.needles * ML) * .55;
    this.fisD.m.emissiveIntensity = gam(l.fis * M);
    this.lcdL.m.emissiveIntensity = this.lcdR.m.emissiveIntensity = gam(Math.max(l.lcd * M, s.rawLight ? l.scale * ML * .85 : 0));
    if (this._k.amb !== l.ambient) { this._k.amb = l.ambient; for (const m of this.mats) m.envMapIntensity = l.ambient * (m.userData.env || 1); this.onambient?.(l.ambient); }
    for (const k in this.lamps) { const a = this.lamps[k], t = on && s.lamps[k] && A2Cluster.hasLamp(s.variant, k) ? 1 : 0; a.on += (t - a.on) * (dt > 1 ? 1 : Math.min(1, dt * 30)); if (Math.abs(t - a.on) < .01) a.on = t;
      a.mesh.visible = a.ghost || a.on > 0; a.m.emissiveIntensity = a.on * (.25 + .85 * l.lamps); a.m.color.setScalar(a.on > .02 ? .4 : .22); a.m.opacity = a.ghost ? Math.max(.3, a.on) : a.on; }
    // Displays nur bei Änderung neu zeichnen
    const kl = s.time + '|' + s.date; if (this._k.l !== kl) { this._k.l = kl; lcdPaint(this.lcdL.c.getContext('2d'), 512, 220, [{ t: s.time, x: 447, y: 20, h: 88, w: 59, gap: 23, col: 46 }, { t: s.date, x: 497, y: 137, h: 68, w: 46, gap: 8, dot: 16 }]); this.lcdL.t.needsUpdate = true; }
    const mi = !!this.speedo.mph, trip = s.tripText != null ? s.tripText : (mi ? s.trip / MILE : s.trip).toFixed(1), odo = String(Math.floor(mi ? s.odo / MILE : s.odo)), showUnit = s.tripText == null || /^\s*\d+\.\d$/.test(s.tripText), kr = trip + '|' + odo + mi + showUnit; if (this._k.r !== kr) { this._k.r = kr; lcdPaint(this.lcdR.c.getContext('2d'), 512, 220, [{ t: trip, x: 480, y: 20, h: 88, w: 56, gap: 16, dot: 8 }, { t: odo, x: 480, y: 137, h: 68, w: 47, gap: 15 }], showUnit ? (mi ? 'miles' : 'km') : ''); this.lcdR.t.needsUpdate = true; }
    this.clock = (this.clock || 0) + (dt < 1 ? dt : 0);
    const F = this._fisView(), anim = !F.bitmap && (F.topIcon === 'washer' || F.mid.type === 'icon' && F.mid.icon === 'temp'); this.phase = anim ? Math.floor(this.clock * 2) % 2 : 0;
    const kf = this.phase + JSON.stringify(F); if (this._k.f !== kf) { this._k.f = kf; this._drawFis(F); }
  }
  /* Was das FIS gerade zeigt: Grundbild plus reihum die aktiven Warnungen */
  _fisView() {
    const s = this.state, f = s.fis, w = [...f.warn]; if (f.autoWarn) { if (s.fuel <= .1) w.push('fuel'); if (s.coolant >= 118) w.push('coolant'); }
    if (f.bitmap || !w.length) return f;
    const n = Math.floor(this.clock / f.warnTime), pick = c => { const l = [...new Set(w)].filter(k => WARN[k][1] === c); return l.length ? l[n % l.length] : null; }, y = pick('gelb'), red = pick('rot'), o = { ...f };
    if (y) { const txt = WARN[y][2]; Object.assign(o, { topColor: 'gelb', topIcon: txt ? null : y, top: txt || [] }); }
    if (red) Object.assign(o, { midColor: 'rot', mid: { type: 'icon', icon: WARN[red][2] } });
    return o;
  }
  _drawFis(f) {
    const b = this.fis.render(f, this.phase), { c, t } = this.fisD, g = c.getContext('2d'), X = 64, Y = 34, W = 14, H = 14;
    const pal = { rot: ['#ff5236', '#4a060a'], gelb: ['#ffc426', '#3f2a02'], aus: ['#000', '#000'] }, z = y => pal[y < 25 ? f.topColor : y >= 75 || y === 25 ? 'rot' : f.midColor] || pal.rot;
    g.fillStyle = '#080102'; g.fillRect(0, 0, c.width, c.height);
    for (const [y0, y1] of [[0, 25], [25, 51], [51, 75], [75, 88]]) { g.fillStyle = z(y0 + 1)[1]; g.fillRect(X - 22, y0 ? Y + y0 * H : Y - 14, 64 * W + 44, (y1 - y0) * H + (y0 ? 0 : 14)); }
    const e = Y + 88 * H, q = g.createLinearGradient(0, e + 40, 0, c.height); q.addColorStop(0, '#080102'); q.addColorStop(1, '#2a0306'); g.fillStyle = q; g.fillRect(X - 22, e + 40, 64 * W + 44, c.height - e - 40); // Spiegelung am unteren Rand
    for (let y = 0; y < 88; y++) { g.fillStyle = z(y)[0]; for (let x = 0; x < 64; x++) if (b[y * 64 + x]) g.fillRect(X + x * W, Y + y * H, W - 1.3, H - 1.3); }
    t.needsUpdate = true;
  }
}
/* EPC (Benziner) und Vorglühen (TDI) teilen sich einen Platz, ECO gibt es nur im 3L */
A2Cluster.hasLamp = (v, k) => k === 'eco' ? v === 'tdi3l' : k === 'epc' || k === 'glow' ? VARIANTS[v].slot === k : true;
A2Cluster.VARIANTS = VARIANTS; A2Cluster.LOOKS = LOOKS; A2Cluster.DIALS = DIALS; A2Cluster.WARN = WARN; A2Cluster.MILE = MILE; A2Cluster.LAMPS = LAMPS; A2Cluster.SYM = SYM;
A2Cluster.FIS_ICONS = { temp: 'Kühlmittel', oil: 'Öldruck', brakewarn: 'Bremse', battery: 'Batterie', bulb: 'Lampe defekt' };
/* Studio-Umgebung für Spiegelungen */
A2Cluster.environment = renderer => { const s = new THREE.Scene(), add = (c, i, w, h, x, y, z) => { const m = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({ color: new THREE.Color(c).multiplyScalar(i), side: THREE.DoubleSide })); m.position.set(x, y, z); m.lookAt(0, 0, 0); s.add(m); };
  s.background = new THREE.Color('#1c1e21'); add('#fff', 5, 9, 4, 0, 7, 3); add('#dfeaff', 2.6, 4, 6, -8, 2, 4); add('#fff1dd', 1.6, 3, 6, 8, 1, 5); add('#8b8f96', .8, 10, 3, 0, -6, 4); add('#cfd6e0', .9, 8, 3, 0, 2, 9);
  add('#fff', 3.2, 9, 5, 2, 5, -7); add('#dfe6f0', 1.8, 5, 5, -7, 0, -6); add('#e9e4da', 1.2, 10, 3, 0, -5, -6);
  const p = new THREE.PMREMGenerator(renderer), t = p.fromScene(s, .03).texture; p.dispose(); return t; };
window.A2Cluster = A2Cluster;
})();
