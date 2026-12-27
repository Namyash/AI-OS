import { describe, expect, it, vi } from 'vitest';
import { event } from '../test/conversation-fakes';
import { readEvents } from './event-stream';

function streamOf(...chunks: Array<string | Uint8Array>): ReadableStream<Uint8Array> {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(typeof chunk === 'string' ? encoder.encode(chunk) : chunk);
      }
      controller.close();
    },
  });
}

async function read(...chunks: Array<string | Uint8Array>): Promise<Array<[string, unknown]>> {
  const events: Array<[string, unknown]> = [];
  await readEvents(
    streamOf(...chunks),
    (name, data) => {
      events.push([name, data]);
      return true;
    },
    () => {},
  );
  return events;
}

describe('reading a stream of events', () => {
  it('hands on every event with its name and its data, in their order', async () => {
    expect(await read(event('begin', { left_out: 0 }) + event('piece', { text: 'Hello\nyou' }))).toEqual([
      ['begin', { left_out: 0 }],
      ['piece', { text: 'Hello\nyou' }],
    ]);
  });

  it('does not mind where the pieces of the stream end, even in the middle of a letter', async () => {
    const bytes = new TextEncoder().encode(event('piece', { text: 'Grüße 🥚' }) + event('end', {}));
    expect(await read(...Array.from(bytes, (_, at) => bytes.slice(at, at + 1)))).toEqual([
      ['piece', { text: 'Grüße 🥚' }],
      ['end', {}],
    ]);
  });

  it('passes over comments and everything else it does not know, and takes other line ends', async () => {
    expect(await read(': still there\n\n', 'id: 7\r\nevent: piece\r\nretry: 5\r\ndata: {"text":"a"}\r\n\r\n')).toEqual([
      ['piece', { text: 'a' }],
    ]);
  });

  it('does not count an event that was cut off', async () => {
    expect(await read(event('piece', { text: 'a' }), 'event: piece\ndata: {"text":"b"}\n')).toHaveLength(1);
  });

  it('stops when the listener has heard enough, whatever comes after it', async () => {
    const heard = vi.fn((name: string) => name !== 'end');
    await readEvents(streamOf(event('piece', {}) + event('end', {}) + event('piece', {})), heard, () => {});
    expect(heard.mock.calls.map(([name]) => name)).toEqual(['piece', 'end']);
  });

  it('tells of every chunk, also of one that holds no event', async () => {
    const onChunk = vi.fn();
    await readEvents(streamOf(': still there\n\n', 'event: pi', 'ece\n'), () => true, onChunk);
    expect(onChunk).toHaveBeenCalledTimes(3);
  });

  it('refuses data that is not JSON, and a line without an end', async () => {
    await expect(read('event: piece\ndata: {"text"\n\n')).rejects.toMatchObject({ kind: 'invalid-response' });
    const endless = 'x'.repeat(1_000_000);
    await expect(read(...Array.from({ length: 5 }, () => endless))).rejects.toMatchObject({ kind: 'invalid-response' });
  });
});
