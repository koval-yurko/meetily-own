import React from 'react';
import { Button } from '@/components/ui/button';
import { SttSettingsForm } from '@/components/SttSettingsForm';
import { OnboardingContainer } from '../OnboardingContainer';
import { useOnboarding } from '@/contexts/OnboardingContext';

/** Step 4: the external transcription service. The app downloads no speech model. */
export function SttSettingsStep() {
  const { goNext } = useOnboarding();

  return (
    <OnboardingContainer
      title="Connect your transcription service"
      description="Live transcripts and imports use the STT gateway. The API key is kept in the macOS Keychain."
      step={4}
      hideProgress={true}
    >
      <div className="w-full max-w-md mx-auto space-y-4">
        <div className="bg-white rounded-lg border border-gray-200 p-4">
          <SttSettingsForm layout="compact" onSave={goNext} />
        </div>
        <Button variant="ghost" className="w-full" onClick={goNext}>
          Skip, set up later in Settings
        </Button>
      </div>
    </OnboardingContainer>
  );
}
