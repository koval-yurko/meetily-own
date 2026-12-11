/**
 * Configuration Service
 *
 * Handles all configuration-related Tauri backend calls.
 * Pure 1-to-1 wrapper - no error handling changes, exact same behavior as direct invoke calls.
 */

import { invoke } from '@tauri-apps/api/core';
import { TranscriptModelProps } from '@/components/TranscriptSettings';
import { backendFetch, jsonBody } from '@/services/backendService';

/** The summary LLM: one OpenAI-compatible endpoint. The API key stays in the macOS keychain. */
export interface ModelConfig {
  provider: 'custom-openai';
  model: string;
  baseUrl?: string | null;
  hasApiKey?: boolean;
  maxTokens?: number | null;
  temperature?: number | null;
  topP?: number | null;
  /** "env" when dev environment variables override the saved settings. */
  source?: 'settings' | 'env';
}

export interface LlmSettings {
  baseUrl: string | null;
  model: string | null;
  hasApiKey: boolean;
  maxTokens: number | null;
  temperature: number | null;
  topP: number | null;
  source: 'settings' | 'env';
}

/** apiKey omitted or null keeps the stored key, "" deletes it, any other value replaces it. */
export interface SaveLlmSettings {
  baseUrl: string;
  model: string;
  apiKey?: string | null;
  maxTokens?: number | null;
  temperature?: number | null;
  topP?: number | null;
}

/** Missing fields fall back to the saved settings and key. */
export interface LlmConnection {
  baseUrl?: string;
  apiKey?: string;
  model?: string;
}

export interface LlmTestResult {
  ok: boolean;
  kind: 'auth' | 'rate_limit' | 'transient' | 'timeout' | 'bad_request' | 'quota' | null;
  message: string;
  streaming: boolean | null;
}

export interface RecordingPreferences {
  device_selection_version: [number, number];
  preferred_mic_device: string | null;
  preferred_system_device: string | null;
}

/**
 * Configuration Service
 * Singleton service for managing app configuration
 */
export class ConfigService {
  /**
   * Get saved transcript model configuration
   * @returns Promise with { provider, model, apiKey }
   */
  async getTranscriptConfig(): Promise<TranscriptModelProps> {
    return backendFetch<TranscriptModelProps>('/settings/transcript');
  }

  /** Get the saved summary LLM settings (never the API key, only whether one is stored). */
  async getModelConfig(): Promise<ModelConfig> {
    const llm = await backendFetch<LlmSettings>('/settings/llm');
    return {
      provider: 'custom-openai',
      model: llm.model ?? '',
      baseUrl: llm.baseUrl,
      hasApiKey: llm.hasApiKey,
      maxTokens: llm.maxTokens,
      temperature: llm.temperature,
      topP: llm.topP,
      source: llm.source,
    };
  }

  async saveLlmSettings(settings: SaveLlmSettings): Promise<void> {
    await backendFetch('/settings/llm', jsonBody('PUT', settings));
  }

  async listLlmModels(connection: LlmConnection): Promise<string[]> {
    return (await backendFetch<{ models: string[] }>('/llm/models', jsonBody('POST', connection))).models;
  }

  async testLlmConnection(connection: LlmConnection): Promise<LlmTestResult> {
    return backendFetch<LlmTestResult>('/llm/test', jsonBody('POST', connection));
  }

  /**
   * Get saved audio device preferences
   * @returns Promise with { preferred_mic_device, preferred_system_device }
   */
  async getRecordingPreferences(): Promise<RecordingPreferences> {
    return invoke<RecordingPreferences>('get_recording_preferences');
  }
}

// Export singleton instance
export const configService = new ConfigService();
