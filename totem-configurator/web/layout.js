/* TOTEM geometry, taken from docs/images/TOTEM_layout.svg (viewBox units). */
"use strict";

const TOTEM = (() => {
  const W = 733.16, H = 267.46;
  const KEY_W = 49.61, KEY_H = 46.77;

  // Index = ZMK key position. [centre x, centre y, rotation]
  const LEFT_TOP = [[67.2, 97.7, -10], [124.5, 53.7, -4], [182.8, 24.8, 0], [233.8, 48.8, 0], [284.8, 56.4, 0]];
  const LEFT_HOME = [[75.5, 145.2, -10], [127.9, 101.8, -4], [182.8, 72.9, 0], [233.8, 97.0, 0], [284.8, 104.6, 0]];
  const LEFT_BOTTOM = [[83.9, 192.6, -10], [131.2, 149.8, -4], [182.8, 121.1, 0], [233.8, 145.2, 0], [284.8, 152.7, 0]];
  const LEFT_OUTER = [29.8, 180.2, -10];
  const LEFT_THUMB = [[219.5, 203.7, 0], [276.1, 211.4, 15], [328.3, 233.2, 30]];
  const mirror = ([x, y, a]) => [Math.round((733.1 - x + 0.2) * 10) / 10, y, a === 0 ? 0 : -a];
  const flip = (row) => row.slice().reverse().map(mirror);

  const keys = [
    ...LEFT_TOP, ...flip(LEFT_TOP),
    ...LEFT_HOME, ...flip(LEFT_HOME),
    LEFT_OUTER, ...LEFT_BOTTOM, ...flip(LEFT_BOTTOM), mirror(LEFT_OUTER),
    ...LEFT_THUMB, ...flip(LEFT_THUMB),
  ].map(([x, y, a], position) => ({ position, x, y, a }));

  const boards = [
    "M.69,160.19l27.77-4.9V14.61c0-1.57,1.27-2.83,2.83-2.83h125.46V.84c0-.46,.38-.84,.84-.84h50.76c.46,0,.84,.38,.84,.84V11.78h135.72c1.57,0,2.83,1.27,2.83,2.83V215.66l15.12,8.73c.4,.23,.54,.74,.31,1.14l-23.97,41.51c-.23,.4-.74,.54-1.14,.31-2.77-1.6-13.03-7.52-21.72-12.54-11.22-6.48-22.44-12.96-47.42-19.65s-37.59-6.69-50.19-6.69c-10.77,0-21.38,0-24.37,0-.46,0-.84-.38-.84-.84v-3.42H31.3c-1.57,0-2.83-1.27-2.83-2.83v-15.72l-19.16,3.38c-.46,.08-.89-.22-.97-.68L.01,161.16c-.08-.46,.22-.89,.68-.97Z",
    "M732.46,160.19l-27.77-4.9V14.61c0-1.57-1.27-2.83-2.83-2.83h-125.46V.84c0-.46-.38-.84-.84-.84h-50.76c-.46,0-.84,.38-.84,.84V11.78h-135.72c-1.57,0-2.83,1.27-2.83,2.83V215.66l-15.12,8.73c-.4,.23-.54,.74-.31,1.14l23.97,41.51c.23,.4,.74,.54,1.14,.31,2.77-1.6,13.03-7.52,21.72-12.54,11.22-6.48,22.44-12.96,47.42-19.65s37.59-6.69,50.19-6.69c10.77,0,21.38,0,24.37,0,.46,0,.84-.38,.84-.84v-3.42h162.23c1.57,0,2.83-1.27,2.83-2.83v-15.72l19.16,3.38c.46,.08,.89-.22,.97-.68l8.32-47.2c.08-.46-.22-.89-.68-.97Z",
  ];

  // Landmarks on the left half; the right half mirrors them.
  const screws = [[103, 21], [313, 21], [336, 191], [39, 216]];
  const controller = { x: 31, y: 16, w: 58, h: 50 };
  const reset = { x: 289, y: 17 };

  const FINGERS = ["pinky", "ring", "middle", "index", "inner index"];
  function describe(p) {
    if (p >= 32) {
      const side = p < 35 ? "Left" : "Right";
      const names = p < 35 ? ["outer", "middle", "inner"] : ["inner", "middle", "outer"];
      return `${side} ${names[(p - 32) % 3]} thumb`;
    }
    if (p === 20) return "Left outer pinky key";
    if (p === 31) return "Right outer pinky key";
    let row, col;
    if (p < 20) { row = p < 10 ? "top" : "home"; col = p % 10; }
    else { row = "bottom"; col = p - 21; }
    const side = col < 5 ? "Left" : "Right";
    const finger = col < 5 ? FINGERS[col] : FINGERS[9 - col];
    return `${side} ${finger}, ${row} row`;
  }

  return { W, H, KEY_W, KEY_H, keys, boards, screws, controller, reset, describe };
})();
