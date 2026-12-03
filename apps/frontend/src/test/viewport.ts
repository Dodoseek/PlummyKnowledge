/** The virtual viewport width of the matchMedia stub (src/test/setup.ts). */
export const DESKTOP_WIDTH = 1280;
export const PHONE_WIDTH = 375;

let width = DESKTOP_WIDTH;

export function viewportWidth(): number {
  return width;
}

/** Emulates a narrow screen for the next render; reset after every test. */
export function setViewportWidth(value: number): void {
  width = value;
}
