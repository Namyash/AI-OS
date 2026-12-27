import { ApiError } from './api-error';

/** The longest line that is taken: far more than the longest answer, and far less than would fill the memory. */
const MAX_LINE_LENGTH = 4_000_000;

function readData(data: string): unknown {
  try {
    return JSON.parse(data);
  } catch {
    throw new ApiError('invalid-response', 'The backend sent an event that was not valid JSON.');
  }
}

/** The text after the name of a field and its colon, and after the one space that may follow them. */
function textAfter(line: string, field: string): string {
  return line.slice(field.length).replace(/^ /, '');
}

/**
 * Reads the events of a `text/event-stream` and hands each to `onEvent` as soon as it is complete, until the stream ends or
 * `onEvent` returns `false`: it has heard enough. The stream arrives in chunks that end anywhere, also in the middle of a
 * letter. `onChunk` hears of every chunk, whatever is in it.
 *
 * Of the format it knows what the backend uses: `event:` and `data:` lines, an empty line after each event, and comments
 * (lines that begin with a colon), which are passed over like everything else.
 */
export async function readEvents(
  stream: ReadableStream<Uint8Array>,
  onEvent: (name: string, data: unknown) => boolean,
  onChunk: () => void,
): Promise<void> {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let unfinished = '';
  let name = '';
  let data: string[] = [];

  const readLine = (line: string): boolean => {
    if (line === '') {
      const goOn = data.length === 0 || onEvent(name, readData(data.join('\n')));
      name = '';
      data = [];
      return goOn;
    }
    if (line.startsWith('event:')) {
      name = textAfter(line, 'event:');
    } else if (line.startsWith('data:')) {
      data.push(textAfter(line, 'data:'));
    }
    return true;
  };

  for (;;) {
    const { done, value } = await reader.read();
    if (done) {
      return; // an event without its empty line was cut off, and does not count
    }
    onChunk();
    const lines = (unfinished + decoder.decode(value, { stream: true })).split('\n');
    unfinished = lines.pop() ?? '';
    if (unfinished.length > MAX_LINE_LENGTH) {
      throw new ApiError('invalid-response', 'The backend sent a line without an end.');
    }
    if (!lines.every((line) => readLine(line.endsWith('\r') ? line.slice(0, -1) : line))) {
      return;
    }
  }
}
