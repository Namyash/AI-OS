/** A part of a message: lines of text, or what stands between two fences. */
export type MessagePart = { kind: 'text'; lines: string[] } | { kind: 'code'; text: string };

/** A line of three or more backticks. Behind the ones that begin a block may stand what kind of code it is. */
const FENCE = /^\s*(`{3,})([^`]*)$/;

function withoutBlankEnds(lines: string[]): string[] {
  const isFull = (line: string) => line.trim() !== '';
  return lines.slice(lines.findIndex(isFull), lines.findLastIndex(isFull) + 1);
}

/**
 * Takes a message apart into text and blocks of code between fences (```), and knows nothing else of what a model may use to
 * lay out its answer. A block whose second fence is missing goes to the end, because the answer may still be written.
 * Lines keep their breaks and their spaces; blank ones around a block give way to its margin.
 */
export function partsOf(message: string): MessagePart[] {
  const parts: MessagePart[] = [];
  let lines: string[] = [];
  let fence: string | null = null;

  const finish = () => {
    if (fence !== null) {
      parts.push({ kind: 'code', text: lines.join('\n') });
    } else if (lines.some((line) => line.trim() !== '')) {
      parts.push({ kind: 'text', lines: withoutBlankEnds(lines) });
    }
    lines = [];
  };

  for (const line of message.split(/\r\n?|\n/)) {
    const [, marks = '', kind = ''] = FENCE.exec(line) ?? [];
    const closes: boolean = fence !== null && marks.length >= fence.length && kind.trim() === '';
    if (closes || (fence === null && marks !== '')) {
      finish();
      fence = closes ? null : marks;
    } else {
      lines.push(line);
    }
  }
  finish();
  return parts;
}
