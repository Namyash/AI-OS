import type { StateMarkKind } from '../../components/StateMark';
import { isAnswerHere, type Talk } from '../../hooks/useConversation';
import { ApiError } from '../../services/api-error';
import type { Assistant } from '../../services/assistant';
import { MAX_MESSAGE_LENGTH, type Message } from '../../services/conversations';
import { describeModel, describeTalking } from '../model/modelStatus';

/** A line that says how something stands. */
export interface Remark {
  mark: StateMarkKind | null;
  words: string;
  /** Something went wrong, and the person has to know at once. */
  urgent: boolean;
}

function remark(mark: StateMarkKind | null, words: string, urgent = false): Remark {
  return { mark, words, urgent };
}

/** How far an answer is, or how it ended. Before the first word the model reads the conversation, which can take long. */
export type Progress = 'reading' | 'thinking' | 'writing' | Message['state'];

/** What stands below an answer; `null` when its words are enough. `problem` is the backend's own sentence, if it has one. */
export function describeAnswer(progress: Progress, problem: string): Remark | null {
  switch (progress) {
    case 'reading':
      return remark('dashed', 'Reading');
    case 'thinking':
      return remark('dashed', 'Thinking');
    case 'writing':
      return null;
    case 'complete':
      return problem === '' ? null : remark('slashed', problem, true);
    case 'stopped':
      return remark('ring', problem || 'Stopped.');
    case 'failed':
      return remark('slashed', problem || 'This answer broke off.', true);
  }
}

/** Who wrote a message. */
export function nameOfAuthor(author: Message['role'], model: string | null): string {
  return author === 'user' ? 'You' : model || 'Assistant';
}

/** An answer in one piece, for those who hear it instead of seeing it. */
export function describeFinished(message: Message, problem: string): string {
  const end = describeAnswer(message.state, problem);
  return [`${nameOfAuthor(message.role, message.model_name)}:`, message.content, end?.words].filter(Boolean).join(' ');
}

export function describeLeftOut(count: number): string {
  const messages = count === 1 ? '1 earlier message' : `${count} earlier messages`;
  return `The model no longer sees ${messages}: the conversation is longer than it can remember.`;
}

/** The day and the time, in words. */
export function formatMoment(milliseconds: number): string {
  const moment = new Date(milliseconds);
  const day = moment.toLocaleDateString('en-GB', { day: 'numeric', month: 'long', year: 'numeric' });
  return `${day}, ${moment.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })}`;
}

/** Characters as the backend counts them, for which every sign is one, whatever it needs in the memory. */
function lengthOf(text: string): number {
  return text.length > MAX_MESSAGE_LENGTH ? [...text].length : text.length;
}

export function canBeSent(draft: string): boolean {
  return draft.trim() !== '' && lengthOf(draft) <= MAX_MESSAGE_LENGTH;
}

/** Why a message was not sent. What was typed is still there, so every sentence says what to do with it. */
function describeRefusal(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === 'message_refused' && error.detail !== null) {
      return error.detail;
    }
    if (error.code === 'assistant_not_ready') {
      return 'The message was not sent, because the model is not ready.';
    }
    if (error.code === 'assistant_busy') {
      return 'Another answer is still being written. Send the message when it is finished.';
    }
    if (error.code === 'not_found') {
      return 'This conversation is not there any more. Begin a new one to send the message.';
    }
    if (error.kind === 'unauthorized') {
      return 'The message was not sent: this window has no valid session with the assistant service.';
    }
  }
  return 'The message could not be sent. Try again in a moment.';
}

/**
 * What stands beside the message box: why nothing can be written, why the last message was not sent, or, when all is well,
 * what to think of the answers: a small real model said that it cannot open files, and then what was in the file.
 */
export function describeBox(talk: Talk, assistant: Assistant): Remark {
  const { answer, draft, trouble } = talk;
  if (answer !== null) {
    if (answer.contact === 'lost') {
      return remark('slashed', 'The connection broke. Looking up what was stored of the answer.', true);
    }
    if (!isAnswerHere(talk)) {
      return remark('dashed', 'An answer is being written in another conversation.');
    }
    return remark('dashed', answer.conversation === null ? 'Sending.' : 'An answer is being written.');
  }
  const { obstacle } = describeTalking(assistant);
  if (trouble !== null) {
    const words =
      trouble.kind === 'refused'
        ? describeRefusal(trouble.error)
        : 'The connection broke. This is all that was stored of the answer.';
    const mark = trouble.kind === 'refused' ? 'barred' : 'slashed';
    return remark(mark, obstacle === '' ? words : `${words} ${obstacle}`, true);
  }
  if (obstacle !== '') {
    return remark(describeModel(assistant).mark, obstacle);
  }
  const length = lengthOf(draft);
  if (length > MAX_MESSAGE_LENGTH) {
    const [has, most] = [length, MAX_MESSAGE_LENGTH].map((count) => count.toLocaleString('en-GB'));
    return remark('barred', `This message is too long: it has ${has} characters, and ${most} are the most.`);
  }
  return remark(null, 'Answers can be wrong or made up.');
}
