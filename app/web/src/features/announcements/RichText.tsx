export type BoldRange = [number, number];

export function boldMarks(length: number, ranges: BoldRange[]) {
  const marks = Array<boolean>(length).fill(false);
  for (const [start, end] of ranges) marks.fill(true, start, end);
  return marks;
}

export function boldRanges(marks: boolean[]): BoldRange[] {
  const ranges: BoldRange[] = [];
  let start = -1;
  for (let index = 0; index <= marks.length; index++) {
    if (marks[index] && start < 0) start = index;
    if (!marks[index] && start >= 0) {
      ranges.push([start, index]);
      start = -1;
    }
  }
  return ranges;
}

export function renderBold(text: string, ranges: BoldRange[] = []) {
  const segments = [];
  let offset = 0;
  for (const [start, end] of ranges) {
    segments.push(text.slice(offset, start));
    segments.push(<strong key={start}>{text.slice(start, end)}</strong>);
    offset = end;
  }
  return [...segments, text.slice(offset)];
}

export function readBoldClipboard(html: string) {
  const template = document.createElement("template");
  template.innerHTML = html;
  let text = "";
  const marks: boolean[] = [];
  function append(value: string, bold: boolean) {
    text += value;
    for (let index = 0; index < value.length; index++) marks.push(bold);
  }
  function visit(node: Node, inherited: boolean) {
    if (node.nodeType === Node.TEXT_NODE) {
      append((node.textContent ?? "").replace(/\r\n?/g, "\n"), inherited);
      return;
    }
    if (!(node instanceof HTMLElement)) return;
    const tag = node.tagName;
    if (["STYLE", "SCRIPT", "NOSCRIPT", "HEAD"].includes(tag)) return;
    if (tag === "BR") {
      append("\n", inherited);
      return;
    }
    const block = [
      "P",
      "DIV",
      "LI",
      "BLOCKQUOTE",
      "PRE",
      "H1",
      "H2",
      "H3",
    ].includes(tag);
    if (block && text && !text.endsWith("\n")) append("\n", false);
    const weight = node.style.fontWeight;
    const bold = weight
      ? weight === "bold" || weight === "bolder" || Number(weight) >= 600
      : inherited || tag === "B" || tag === "STRONG";
    for (const child of node.childNodes) visit(child, bold);
    if (block && text && !text.endsWith("\n")) append("\n", false);
  }
  for (const child of template.content.childNodes) visit(child, false);
  if (text.endsWith("\n")) {
    text = text.slice(0, -1);
    marks.pop();
  }
  return { text, marks };
}
