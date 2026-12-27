import type { Assistant } from '../services/assistant';

export const TOY = { file: 'toy.gguf', name: 'Toy model' } as const;

export const NONE: Assistant = { state: 'none', model: null, message: '' };
export const LOADING: Assistant = { state: 'loading', model: TOY, message: '' };
export const READY: Assistant = { state: 'ready', model: TOY, message: '' };
export const FAILED: Assistant = { state: 'failed', model: TOY, message: 'There was not enough memory for it.' };
export const UNAVAILABLE: Assistant = { state: 'unavailable', model: null, message: 'The engine does not answer.' };
