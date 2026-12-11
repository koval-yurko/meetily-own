import { describe, expect, test } from 'bun:test';
import { llmConnection, llmSettingsPayload, type LlmForm } from '../../src/components/ModelSettingsModal';

const form = (overrides: Partial<LlmForm> = {}): LlmForm => ({
  baseUrl: ' https://llm.example/v1 ', apiKey: '', model: 'gpt-x',
  maxTokens: '', temperature: '0.2', topP: '', ...overrides,
});

describe('LLM settings form', () => {
  test('an empty API key input keeps the stored key: the save body has no apiKey', () => {
    expect(llmSettingsPayload(form())).toEqual({
      baseUrl: 'https://llm.example/v1', model: 'gpt-x', maxTokens: null, temperature: 0.2, topP: null,
    });
  });

  test('a typed API key is sent once in the save body', () => {
    expect(llmSettingsPayload(form({ apiKey: 'sk-new', maxTokens: '2048' }))).toMatchObject({ apiKey: 'sk-new', maxTokens: 2048 });
  });

  test('model listing and connection tests send only the typed fields', () => {
    expect(llmConnection(form())).toEqual({ baseUrl: 'https://llm.example/v1', model: 'gpt-x' });
    expect(llmConnection(form({ baseUrl: '', model: '', apiKey: 'sk-new' }))).toEqual({ apiKey: 'sk-new' });
  });
});
