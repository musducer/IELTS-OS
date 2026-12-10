/** Paint only selected text inside editable annotation regions. Never wrap controls or chart structure. */
export const markEligibleSelection = (range: Range): HTMLElement[] => {
  const root = range.commonAncestorContainer;
  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
  const selected: Array<{ node: Text; from: number; to: number; container: HTMLElement }> = [];
  let examRegion: Element | null = null;
  let node: Node | null = root.nodeType === Node.TEXT_NODE ? root : walker.nextNode();
  while (node) {
    const parent = node.parentElement;
    const container = parent?.closest<HTMLElement>('.highlightable-content');
    const region = container?.closest('.exam-content-block');
    if (container && region && !parent?.closest('input, textarea, button, select, [contenteditable="true"], [aria-hidden="true"], .idp-flowchart-arrow, .idp-flow-arrow, .idp-dropzone')
        && range.intersectsNode(node) && node.textContent?.trim()) {
      if (!examRegion) examRegion = region;
      if (region === examRegion) {
        const text = node as Text;
        const from = range.startContainer === node ? range.startOffset : 0;
        const to = range.endContainer === node ? range.endOffset : text.length;
        if (to > from) selected.push({ node: text, from, to, container });
      }
    }
    node = walker.nextNode();
  }
  const containers: HTMLElement[] = [];
  for (const { node: text, from, to, container } of selected) {
    const middle = from ? text.splitText(from) : text;
    if (to - from < middle.length) middle.splitText(to - from);
    const wrapper = document.createElement('span');
    wrapper.className = 'idp-temp-selection';
    middle.parentNode?.insertBefore(wrapper, middle);
    wrapper.appendChild(middle);
    if (!containers.includes(container)) containers.push(container);
  }
  return containers;
};
