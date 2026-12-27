// @vitest-environment node
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { describe, expect, it } from 'vitest';

/** What the page of the conversation takes for granted about the backend, read from the backend's own source. */
const repository = join(dirname(fileURLToPath(import.meta.url)), '..', '..');
const source = (...path: string[]) => readFileSync(join(repository, ...path), 'utf8');

const page = (...path: string[]) => source('frontend', 'src', ...path);
const words = (text: string | undefined) => [...(text ?? '').matchAll(/['"]([a-z ]+)['"]/g)].map((match) => match[1]);
/** A number that is given a name in one of the two languages: `NAME = 1_000`, `NAME = 1.0`. */
const number = (text: string, name: string) =>
  Number(new RegExp(`\\b${name} = ([\\d_.]+)`).exec(text)?.[1]?.replaceAll('_', ''));

describe('the page and the backend agree', () => {
  const assistant = source('backend', 'llm', 'assistant.py');
  const talk = source('backend', 'llm', 'talk.py');
  const routes = source('backend', 'api', 'conversations.py');
  const conversations = page('services', 'conversations.ts');

  it('on the states of the assistant', () => {
    const theirs = words(/type AssistantState = Literal\[(.*)\]/.exec(assistant)?.[1]);
    expect(theirs).toHaveLength(5);
    expect(words(/export type AssistantState = (.*);/.exec(page('services', 'assistant.ts'))?.[1])).toEqual(theirs);
  });

  it('on who writes a message, and how an answer can end', () => {
    const roles = words(/role: Literal\[(.*)\]/.exec(routes)?.[1]);
    const states = words(/state: Literal\[(.*)\]/.exec(routes)?.[1]);
    expect([roles.length, states.length]).toEqual([2, 3]);
    expect(words(/const ROLES[^=]*= \[(.*)\]/.exec(conversations)?.[1])).toEqual(roles);
    expect(words(/const STATES[^=]*= \[(.*)\]/.exec(conversations)?.[1])).toEqual(states);
  });

  it('on the events of an answer', () => {
    const theirs = ['begin', ...words(/type EventName = Literal\[(.*)\]/.exec(talk)?.[1])];
    expect(theirs).toHaveLength(4);
    expect(routes).toContain('"begin"');
    expect([...conversations.matchAll(/\| \{ name: '([a-z]+)'/g)].map((match) => match[1])).toEqual(theirs);
  });

  it('on how long a message can be', () => {
    expect(number(conversations, 'MAX_MESSAGE_LENGTH')).toBe(number(routes, 'LONGEST_MESSAGE'));
  });
});

describe('the page is patient enough', () => {
  const stillThere = number(source('backend', 'api', 'conversations.py'), 'STILL_THERE_SECONDS') * 1_000;

  it('for the silence between two signs of life, on a computer that is busy with the model', () => {
    expect(stillThere).toBeGreaterThan(0);
    expect(number(page('services', 'conversations.ts'), 'ANSWER_SILENCE_MS')).toBeGreaterThanOrEqual(20 * stillThere);
  });

  it('for the backend to notice that a connection broke, before it asks what was stored', () => {
    expect(number(page('hooks', 'useConversation.ts'), 'STORING_MS')).toBeGreaterThanOrEqual(2 * stillThere);
  });

  it('for the engine, which the backend asks how the model is', () => {
    const quick = number(source('model_runtime', 'adapters', 'llama_cpp.py'), 'QUICK_SECONDS') * 1_000;
    expect(quick).toBeGreaterThan(0);
    expect(number(page('services', 'assistant.ts'), 'ASSISTANT_TIMEOUT_MS')).toBeGreaterThan(quick);
  });

  it('for a whole sentence about why something was refused', () => {
    const theirs = number(source('backend', 'core', 'errors.py'), '_MAX_DETAIL_LENGTH');
    expect(theirs).toBeGreaterThan(0);
    expect(number(page('services', 'api-client.ts'), 'MAX_DETAIL_LENGTH')).toBeGreaterThanOrEqual(theirs);
  });
});
