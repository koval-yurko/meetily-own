'use client';

import { useCallback, useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { useConfig } from '@/contexts/ConfigContext';
import {
  configService,
  type LlmConnection,
  type LlmTestResult,
  type ModelConfig,
  type SaveLlmSettings,
} from '@/services/configService';

export type { ModelConfig };

export interface LlmForm {
  baseUrl: string;
  apiKey: string;
  model: string;
  maxTokens: string;
  temperature: string;
  topP: string;
}

const text = (value: number | string | null | undefined) => (value == null ? '' : String(value));
const optionalNumber = (value: string) => (value.trim() === '' ? null : Number(value));

function formFromConfig(config: ModelConfig): LlmForm {
  return {
    baseUrl: text(config.baseUrl),
    apiKey: '',
    model: config.model,
    maxTokens: text(config.maxTokens),
    temperature: text(config.temperature),
    topP: text(config.topP),
  };
}

/** The PUT /settings/llm body; an empty API key input keeps the stored key. */
export function llmSettingsPayload(form: LlmForm): SaveLlmSettings {
  return {
    baseUrl: form.baseUrl.trim(),
    model: form.model.trim(),
    ...(form.apiKey ? { apiKey: form.apiKey } : {}),
    maxTokens: optionalNumber(form.maxTokens),
    temperature: optionalNumber(form.temperature),
    topP: optionalNumber(form.topP),
  };
}

/** Body for /llm/models and /llm/test; empty fields fall back to the saved settings. */
export function llmConnection(form: LlmForm): LlmConnection {
  return {
    ...(form.baseUrl.trim() ? { baseUrl: form.baseUrl.trim() } : {}),
    ...(form.apiKey ? { apiKey: form.apiKey } : {}),
    ...(form.model.trim() ? { model: form.model.trim() } : {}),
  };
}

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

interface ModelSettingsModalProps {
  /** Called after the settings are saved. */
  onSave?: (config: ModelConfig) => void | Promise<void>;
  layout?: 'inline' | 'dialog' | 'compact';
}

/** Settings form of the summary LLM: one OpenAI-compatible endpoint. */
export function ModelSettingsModal({ onSave, layout = 'inline' }: ModelSettingsModalProps) {
  const { modelConfig, setModelConfig } = useConfig();
  const [form, setForm] = useState<LlmForm>(() => formFromConfig(modelConfig));
  const [models, setModels] = useState<string[]>([]);
  const [modelsError, setModelsError] = useState<string | null>(null);
  const [isLoadingModels, setIsLoadingModels] = useState(false);
  const [testResult, setTestResult] = useState<LlmTestResult | null>(null);
  const [isTesting, setIsTesting] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => setForm(formFromConfig(modelConfig)), [modelConfig]);

  const update = (field: keyof LlmForm) => (event: React.ChangeEvent<HTMLInputElement>) => {
    const value = event.target.value;
    setForm(prev => ({ ...prev, [field]: value }));
    setTestResult(null);
  };

  const loadModels = useCallback(async (connection: LlmConnection) => {
    setIsLoadingModels(true);
    setModelsError(null);
    try {
      setModels(await configService.listLlmModels(connection));
    } catch (error) {
      setModels([]);
      setModelsError(errorText(error));
    } finally {
      setIsLoadingModels(false);
    }
  }, []);

  // List the models of the saved endpoint when the form opens.
  useEffect(() => {
    if (modelConfig.baseUrl) void loadModels({});
  }, [modelConfig.baseUrl, loadModels]);

  const testConnection = async () => {
    setIsTesting(true);
    setTestResult(null);
    try {
      setTestResult(await configService.testLlmConnection(llmConnection(form)));
    } catch (error) {
      setTestResult({ ok: false, kind: null, message: errorText(error), streaming: null });
    } finally {
      setIsTesting(false);
    }
  };

  const save = async () => {
    const payload = llmSettingsPayload(form);
    setIsSaving(true);
    try {
      await configService.saveLlmSettings(payload);
      const saved: ModelConfig = {
        provider: 'custom-openai',
        model: payload.model,
        baseUrl: payload.baseUrl,
        hasApiKey: Boolean(modelConfig.hasApiKey || payload.apiKey),
        maxTokens: payload.maxTokens,
        temperature: payload.temperature,
        topP: payload.topP,
        source: modelConfig.source,
      };
      setModelConfig(saved);
      toast.success('LLM settings saved');
      await onSave?.(saved);
    } catch (error) {
      toast.error('Failed to save LLM settings', { description: errorText(error) });
    } finally {
      setIsSaving(false);
    }
  };

  const modelChoices = form.model && !models.includes(form.model) ? [form.model, ...models] : models;
  const canSave = Boolean(form.baseUrl.trim() && form.model.trim()) && !isSaving;

  return (
    <div className={layout === 'inline' ? 'space-y-4' : 'space-y-3'}>
      {layout === 'dialog' && <h3 className="text-lg font-semibold">Summary LLM</h3>}
      {modelConfig.source === 'env' && (
        <p className="text-xs text-amber-700 bg-amber-50 rounded-md p-2">
          Development environment variables override these settings. You can still save them.
        </p>
      )}

      <div className="space-y-1">
        <Label htmlFor="llm-base-url">Base URL</Label>
        <Input
          id="llm-base-url"
          placeholder="https://host/v1"
          value={form.baseUrl}
          onChange={update('baseUrl')}
        />
      </div>

      <div className="space-y-1">
        <Label htmlFor="llm-api-key">API key</Label>
        <Input
          id="llm-api-key"
          type="password"
          autoComplete="off"
          placeholder={modelConfig.hasApiKey ? 'Saved in Keychain' : 'API key'}
          value={form.apiKey}
          onChange={update('apiKey')}
        />
        {modelConfig.hasApiKey && (
          <p className="text-xs text-gray-500">Leave empty to keep the saved key.</p>
        )}
      </div>

      <div className="space-y-1">
        <Label htmlFor="llm-model">Model</Label>
        <div className="flex gap-2">
          {models.length > 0 ? (
            <Select value={form.model} onValueChange={model => { setForm(prev => ({ ...prev, model })); setTestResult(null); }}>
              <SelectTrigger id="llm-model" className="flex-1">
                <SelectValue placeholder="Select a model" />
              </SelectTrigger>
              <SelectContent>
                {modelChoices.map(model => (
                  <SelectItem key={model} value={model}>{model}</SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : (
            <Input id="llm-model" className="flex-1" placeholder="Model name" value={form.model} onChange={update('model')} />
          )}
          <Button
            type="button"
            variant="outline"
            size="icon"
            title="Refresh the model list"
            aria-label="Refresh the model list"
            disabled={isLoadingModels}
            onClick={() => void loadModels(llmConnection(form))}
          >
            <RefreshCw className={isLoadingModels ? 'animate-spin' : undefined} />
          </Button>
        </div>
        {modelsError && (
          <p className="text-xs text-amber-700">Could not list the models: {modelsError} Type the model name instead.</p>
        )}
      </div>

      {layout !== 'compact' && (
        <details className="text-sm">
          <summary className="cursor-pointer text-gray-700">Advanced</summary>
          <div className="grid grid-cols-3 gap-2 mt-2">
            <div className="space-y-1">
              <Label htmlFor="llm-max-tokens">Max tokens</Label>
              <Input id="llm-max-tokens" type="number" min={1} value={form.maxTokens} onChange={update('maxTokens')} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="llm-temperature">Temperature</Label>
              <Input id="llm-temperature" type="number" step="0.1" min={0} max={2} value={form.temperature} onChange={update('temperature')} />
            </div>
            <div className="space-y-1">
              <Label htmlFor="llm-top-p">Top P</Label>
              <Input id="llm-top-p" type="number" step="0.05" min={0} max={1} value={form.topP} onChange={update('topP')} />
            </div>
          </div>
        </details>
      )}

      {testResult && (
        <div
          role="status"
          className={`text-sm rounded-md p-2 ${testResult.ok ? 'bg-green-50 text-green-700' : 'bg-red-50 text-red-700'}`}
        >
          <p>{testResult.message}</p>
          {testResult.ok && testResult.streaming !== null && (
            <p className="text-xs mt-1">
              Streaming: {testResult.streaming ? 'supported' : 'not supported, progress is shown per chunk'}
            </p>
          )}
        </div>
      )}

      <div className="flex justify-end gap-2">
        <Button type="button" variant="outline" disabled={isTesting} onClick={() => void testConnection()}>
          {isTesting ? 'Testing...' : 'Test connection'}
        </Button>
        <Button type="button" disabled={!canSave} onClick={() => void save()}>
          {isSaving ? 'Saving...' : 'Save'}
        </Button>
      </div>
    </div>
  );
}
