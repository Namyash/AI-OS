import type { StateMarkKind } from '../../components/StateMark';
import type { Assistant } from '../../services/assistant';

/** What the UI says about the model in use. All wording about its state lives here. */

/** For the header. */
export interface ModelStatus {
  mark: StateMarkKind;
  /** The state in a few words, or just the model's name when all is well. */
  label: string;
  /** What is wrong, in plain words; empty when nothing is. */
  reason: string;
}

/** For the page of the conversation: whether one can talk to the model, and what to do when not. */
export interface TalkingStatus {
  /** What stands there while there is no message yet. */
  heading: string;
  introduction: string;
  /** Whether a model has to be chosen first. */
  needsModel: boolean;
  /** Why no message can be written; empty when one can. */
  obstacle: string;
}

const NOT_ANSWERING = 'The part of the system that runs the models does not answer.';

function nameOf({ model }: Assistant): string {
  return model?.name || 'The model';
}

/** `null`: the backend has not said it yet. */
export function describeModel(assistant: Assistant | null): ModelStatus {
  if (assistant === null) {
    return { mark: 'dashed', label: 'Looking for the model', reason: '' };
  }
  const { state, message } = assistant;
  switch (state) {
    case 'none':
      return { mark: 'ring', label: 'No model loaded', reason: message };
    case 'loading':
      return { mark: 'dashed', label: `Loading ${nameOf(assistant)}`, reason: message };
    case 'ready':
      return { mark: 'solid', label: nameOf(assistant), reason: message };
    case 'failed':
      return { mark: 'slashed', label: 'Model failed', reason: message };
    case 'unavailable':
      return { mark: 'slashed', label: 'No model loaded', reason: message || NOT_ANSWERING };
  }
}

export function describeTalking(assistant: Assistant): TalkingStatus {
  const name = nameOf(assistant);
  const choose = { heading: 'Choose a model to begin', needsModel: true };
  switch (assistant.state) {
    case 'none':
      return {
        ...choose,
        introduction:
          'The assistant thinks with a model, and you choose which one. Open the models, bring one in if there is none yet, and use it.',
        obstacle: 'Messaging is off until a model is loaded.',
      };
    case 'loading':
      return {
        heading: `Loading ${name}`,
        introduction: 'This takes from a few seconds to some minutes, depending on the size of the model.',
        needsModel: false,
        obstacle: 'You can write as soon as the model is loaded.',
      };
    case 'ready':
      return {
        heading: `Talk to ${name}`,
        introduction:
          'Write a message below and press Enter. Shift+Enter begins a new line. The answer appears here, word by word.',
        needsModel: false,
        obstacle: '',
      };
    case 'failed':
      return {
        ...choose,
        introduction: `${name} is not running. ${assistant.message} Open the models to try it again, or to use another one.`,
        obstacle: 'Messaging is off, because the model has failed.',
      };
    case 'unavailable':
      return {
        ...choose,
        introduction: `${assistant.message || NOT_ANSWERING} This page keeps asking.`,
        obstacle: 'Messaging is off until a model is loaded.',
      };
  }
}
