import React from 'react';
import { Button } from '@/components/ui/button';
import { ModelSettingsModal } from '@/components/ModelSettingsModal';
import { OnboardingContainer } from '../OnboardingContainer';
import { useOnboarding } from '@/contexts/OnboardingContext';

export function LlmSettingsStep() {
  const { goNext } = useOnboarding();

  return (
    <OnboardingContainer
      title="Connect your summary LLM"
      description="Summaries use an OpenAI-compatible endpoint. The API key is kept in the macOS Keychain."
      step={3}
      hideProgress={true}
    >
      <div className="w-full max-w-md mx-auto space-y-4">
        <div className="bg-white rounded-lg border border-gray-200 p-4">
          <ModelSettingsModal layout="compact" onSave={goNext} />
        </div>
        <Button variant="ghost" className="w-full" onClick={goNext}>
          Skip, set up later in Settings
        </Button>
      </div>
    </OnboardingContainer>
  );
}
