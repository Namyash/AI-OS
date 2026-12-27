import { describe, expect, it } from 'vitest';
import { partsOf } from './messageParts';

const text = (...lines: string[]) => ({ kind: 'text', lines });
const code = (block: string) => ({ kind: 'code', text: block });

describe('the parts of a message', () => {
  it('keeps every line and every space of a text', () => {
    expect(partsOf('one\n  two\n\nthree  ')).toEqual([text('one', '  two', '', 'three  ')]);
    expect(partsOf('one\r\ntwo\rthree')).toEqual([text('one', 'two', 'three')]);
  });

  it('takes what stands between two fences as a block of code, without the fences', () => {
    expect(partsOf('Look:\n\n```python\nif a:\n    b()\n\n```\n\nThat is all.')).toEqual([
      text('Look:'),
      code('if a:\n    b()\n'),
      text('That is all.'),
    ]);
  });

  it('takes a block to the end while its second fence is still to come', () => {
    expect(partsOf('Look:\n```\na = 1\nb')).toEqual([text('Look:'), code('a = 1\nb')]);
  });

  it('ends a block only with a fence that is as long as the first one, and has nothing behind it', () => {
    expect(partsOf('````\n```\nx\n```\n````\nend')).toEqual([code('```\nx\n```'), text('end')]);
    expect(partsOf('```\na\n``` b\n```')).toEqual([code('a\n``` b')]);
  });

  it('takes backticks within a line for what they are', () => {
    expect(partsOf('Use `ls` or ```ls -l``` here.')).toEqual([text('Use `ls` or ```ls -l``` here.')]);
  });

  it('finds a fence that is moved in, as in a list', () => {
    expect(partsOf('1. Type:\n   ```sh\n   ls\n   ```')).toEqual([text('1. Type:'), code('   ls')]);
  });

  it('has nothing to show for blank lines alone', () => {
    expect(partsOf('')).toEqual([]);
    expect(partsOf('\n \n')).toEqual([]);
    expect(partsOf('\n\nHello\n\n')).toEqual([text('Hello')]);
  });
});
