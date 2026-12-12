'use client';

import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@/components/ui/select';
import { LANGUAGES } from '@/constants/languages';
import { configService, type SttSettings, type SttTestResult } from '@/services/configService';

const errorText = (error: unknown) => (error instanceof Error ? error.message : String(error));

interface SttSettingsFormProps {
  /** Called after the settings are saved. */
  onSave?: () => void | Promise<void>;
  layout?: 'inline' | 'compact';
}

/**
 * Settings of the external STT service (STT-B Whisper turbo): gateway URL, API key (macOS keychain),
 * language, and "Test connection". 1 gateway and 1 key serve the live transcript and the batch jobs.
 */
export function SttSettingsForm({ onSave, layout = 'inline' }: SttSettingsFormProps) {
  const [saved, setSaved] = useState<SttSettings | null>(null);
  const [baseUrl, setBaseUrl] = useState('');
  const [apiKey, setApiKey] = useState('');
  const [language, setLanguage] = useState('auto');
  const [diarize, setDiarize] = useState(false);
  const [testResult, setTestResult] = useState<SttTestResult | null>(null);
  const [isTesting, setIsTesting] = useState(false);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    configService.getSttSettings()
      .then(settings => {
        setSaved(settings);
        setBaseUrl(settings.baseUrl);
        setLanguage(settings.language || 'auto');
        setDiarize(settings.diarize);
      })
      .catch(error => toast.error('Could not load the transcription settings', { description: errorText(error) }));
  }, []);

  const testConnection = async () => {
    setIsTesting(true);
    setTestResult(null);
    try {
      setTestResult(await configService.testSttConnection({
        ...(baseUrl.trim() ? { baseUrl: baseUrl.trim() } : {}),
        ...(apiKey ? { apiKey } : {}),
      }));
    } catch (error) {
      setTestResult({ ok: false, kind: 'transient', message: errorText(error) });
    } finally {
      setIsTesting(false);
    }
  };

  const save = async () => {
    setIsSaving(true);
    try {
      await configService.saveSttSettings({
        baseUrl: baseUrl.trim(),
        ...(apiKey ? { apiKey } : {}),
        language,
        diarize,
      });
      setSaved(prev => prev && { ...prev, baseUrl: baseUrl.trim(), language, diarize, hasApiKey: prev.hasApiKey || Boolean(apiKey) });
      setApiKey('');
      toast.success('Transcription settings saved');
      await onSave?.();
    } catch (error) {
      toast.error('Failed to save the transcription settings', { description: errorText(error) });
    } finally {
      setIsSaving(false);
    }
  };

  const canSave = Boolean(baseUrl.trim()) && Boolean(apiKey || saved?.hasApiKey) && !isSaving;

  return (
    <div className={layout === 'inline' ? 'space-y-4' : 'space-y-3'}>
      {saved?.source === 'env' && (
        <p className="text-xs text-amber-700 bg-amber-50 rounded-md p-2">
          Development environment variables override these settings. You can still save them.
        </p>
      )}

      <div className="space-y-1">
        <Label htmlFor="stt-base-url">Gateway URL</Label>
        <Input id="stt-base-url" placeholder="https://gateway/modal" value={baseUrl}
          onChange={e => { setBaseUrl(e.target.value); setTestResult(null); }} />
      </div>

      <div className="space-y-1">
        <Label htmlFor="stt-api-key">API key</Label>
        <Input id="stt-api-key" type="password" autoComplete="off"
          placeholder={saved?.hasApiKey ? 'Saved in Keychain' : 'API key'} value={apiKey}
          onChange={e => { setApiKey(e.target.value); setTestResult(null); }} />
        {saved?.hasApiKey && <p className="text-xs text-gray-500">Leave empty to keep the saved key.</p>}
      </div>

      <div className="space-y-1">
        <Label htmlFor="stt-language">Language</Label>
        <Select value={language} onValueChange={setLanguage}>
          <SelectTrigger id="stt-language">
            <SelectValue placeholder="Select a language" />
          </SelectTrigger>
          <SelectContent className="max-h-60">
            {LANGUAGES.map(lang => (
              <SelectItem key={lang.code} value={lang.code}>{lang.name}</SelectItem>
            ))}
          </SelectContent>
        </Select>
        <p className="text-xs text-gray-500">A fixed language is more accurate than auto-detect.</p>
      </div>

      {layout === 'inline' && (
        <label className="flex items-start gap-2 text-sm">
          <input type="checkbox" className="mt-1" checked={diarize} onChange={e => setDiarize(e.target.checked)} />
          <span>
            Speakers in imports and re-transcriptions
            <span className="block text-xs text-gray-500">Uses more GPU time of the transcription service.</span>
          </span>
        </label>
      )}

      {testResult && (
        <div role="status"
          className={`text-sm rounded-md p-2 ${testResult.ok ? 'bg-green-50 text-green-700' : testResult.kind === 'warming' ? 'bg-amber-50 text-amber-700' : 'bg-red-50 text-red-700'}`}>
          {testResult.message}
        </div>
      )}

      {isTesting && (
        <p className="text-xs text-gray-500">A service that was idle can take 1 to 4 minutes to start.</p>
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
