import { render, screen } from '@testing-library/react';
import type { ComponentProps } from 'react';
import { describe, expect, it } from 'vitest';
import { MessageEntry } from './MessageEntry';

type Props = ComponentProps<typeof MessageEntry>;

const ANSWER: Props = { author: 'assistant', model: 'Toy model', content: 'Hello.', progress: 'complete', problem: '' };

function renderEntry(overrides: Partial<Props> = {}) {
  return render(
    <ol>
      <MessageEntry {...ANSWER} {...overrides} />
    </ol>,
  );
}

const lines = (container: HTMLElement) =>
  [...container.querySelectorAll('.message__text > p')].map((line) => line.textContent);

describe('a message', () => {
  it('names who wrote it', () => {
    renderEntry();
    expect(screen.getByRole('listitem')).toHaveTextContent('Toy modelHello.');
  });

  it('names the person to those who do not see where it stands', () => {
    renderEntry({ author: 'user', model: null, content: 'Hi' });
    expect(screen.getByText('You')).toHaveClass('visually-hidden');
  });

  it('shows markup of any kind as the text it is', () => {
    const content = '<img src=x onerror=alert(1)> <b>bold</b> &amp; **stars** [link](javascript:alert(1))';
    const { container } = renderEntry({ content });
    expect(lines(container)).toEqual([content]);
    expect(container.querySelector('img, b, a')).toBeNull();
  });

  it('keeps the breaks between lines, and puts code between fences into a block', () => {
    const { container } = renderEntry({ content: 'one\n\ntwo\n```js\nlet a = "<i>";\n```' });
    expect(lines(container)).toEqual(['one', '', 'two']);
    expect(container.querySelector('pre code')?.textContent).toBe('let a = "<i>";');
  });

  it.each<[string, Partial<Props>, string]>([
    ['is being prepared', { content: '', progress: 'reading' }, 'Reading'],
    ['is being thought about', { content: '', progress: 'thinking' }, 'Thinking'],
    ['was stopped', { progress: 'stopped' }, 'Stopped.'],
    ['was stopped for a reason', { progress: 'stopped', problem: 'It is full.' }, 'It is full.'],
    ['has failed', { progress: 'failed' }, 'This answer broke off.'],
    ['has failed for a reason', { progress: 'failed', problem: 'The model has ended.' }, 'The model has ended.'],
    ['is complete, but something else went wrong', { problem: 'It could not be stored.' }, 'It could not be stored.'],
  ])('says when an answer %s', (_name, props, words) => {
    const { container } = renderEntry(props);
    expect(container.querySelector('.message__end')).toHaveTextContent(words);
  });

  it.each<[string, Partial<Props>]>([
    ['an answer that is complete', {}],
    ['an answer that is growing', { progress: 'writing' }],
    ['a message of the person', { author: 'user', model: null }],
  ])('says nothing more about %s', (_name, props) => {
    const { container } = renderEntry(props);
    expect(container.querySelector('.message__end')).toBeNull();
  });
});
