import React, { useEffect } from 'react';
import { useOnboarding } from '@/contexts/OnboardingContext';
import {
  WelcomeStep,
  PermissionsStep,
  SttSettingsStep,
  SetupOverviewStep,
  LlmSettingsStep,
} from './steps';

interface OnboardingFlowProps {
  onComplete: () => void;
}

export function OnboardingFlow({ onComplete }: OnboardingFlowProps) {
  const { currentStep } = useOnboarding();
  const [isMac, setIsMac] = React.useState(false);

  useEffect(() => {
    // Check if running on macOS
    const checkPlatform = async () => {
      try {
        // Dynamic import to avoid SSR issues if any
        const { platform } = await import('@tauri-apps/plugin-os');
        setIsMac(platform() === 'macos');
      } catch (e) {
        console.error('Failed to detect platform:', e);
        // Fallback
        setIsMac(navigator.userAgent.includes('Mac'));
      }
    };
    checkPlatform();
  }, []);

  // Step 1: Welcome - Introduce Meetily features
  // Step 2: Setup Overview - Database initialization + show the setup steps
  // Step 3: Summary LLM - OpenAI-compatible endpoint (can be skipped)
  // Step 4: Transcription - the external STT service (can be skipped); nothing is downloaded
  // Step 5: Permissions - Request mic + system audio (macOS only)

  return (
    <div className="onboarding-flow">
      {currentStep === 1 && <WelcomeStep />}
      {currentStep === 2 && <SetupOverviewStep />}
      {currentStep === 3 && <LlmSettingsStep />}
      {currentStep === 4 && <SttSettingsStep />}
      {currentStep === 5 && isMac && <PermissionsStep />}
    </div>
  );
}
