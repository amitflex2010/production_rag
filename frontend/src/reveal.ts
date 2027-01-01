/** A ref that brings what has just appeared into view: the question box covers the bottom edge. */
export function reveal(element: HTMLElement | null) {
  // Not there in the test environment.
  if (element && "scrollIntoView" in element) element.scrollIntoView({ block: "nearest" });
}
