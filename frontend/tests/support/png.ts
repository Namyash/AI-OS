import { inflateSync } from 'node:zlib';

export interface Picture {
  width: number;
  height: number;
  /** Red, green and blue of each spot, 0 to 255, row by row from the upper left. */
  rgb: Uint8Array;
}

/** Reads the kind of PNG this repository holds: 8 bits for each of red, green and blue, not interlaced. */
export function readPng(file: Buffer): Picture {
  const chunks = new Map<string, Buffer[]>();
  for (let at = 8; at < file.length; ) {
    const length = file.readUInt32BE(at);
    const type = file.toString('latin1', at + 4, at + 8);
    chunks.set(type, [...(chunks.get(type) ?? []), file.subarray(at + 8, at + 8 + length)]);
    at += length + 12;
  }
  const header = chunks.get('IHDR')?.[0];
  if (header === undefined || header[8] !== 8 || header[9] !== 2 || header[12] !== 0) {
    throw new Error('not an 8-bit RGB PNG without interlacing');
  }
  const width = header.readUInt32BE(0);
  const height = header.readUInt32BE(4);
  const packed = inflateSync(Buffer.concat(chunks.get('IDAT') ?? []));
  const stride = width * 3;
  const rgb = new Uint8Array(stride * height);
  for (let row = 0; row < height; row += 1) {
    const filter = packed[row * (stride + 1)] ?? 0;
    for (let column = 0; column < stride; column += 1) {
      const left = column >= 3 ? (rgb[row * stride + column - 3] ?? 0) : 0;
      const up = row > 0 ? (rgb[(row - 1) * stride + column] ?? 0) : 0;
      const corner = row > 0 && column >= 3 ? (rgb[(row - 1) * stride + column - 3] ?? 0) : 0;
      const predicted = [0, left, up, (left + up) >> 1, paeth(left, up, corner)][filter] ?? 0;
      rgb[row * stride + column] = (packed[row * (stride + 1) + 1 + column] ?? 0) + predicted;
    }
  }
  return { width, height, rgb };
}

/** The neighbour that is nearest to "left plus up minus corner", as the PNG specification puts it. */
function paeth(left: number, up: number, corner: number): number {
  const estimate = left + up - corner;
  const [toLeft, toUp, toCorner] = [left, up, corner].map((value) => Math.abs(estimate - value)) as [
    number,
    number,
    number,
  ];
  if (toLeft <= toUp && toLeft <= toCorner) {
    return left;
  }
  return toUp <= toCorner ? up : corner;
}
