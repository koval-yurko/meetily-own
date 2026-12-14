'use client';

import { Suspense } from 'react';
import { useSearchParams } from 'next/navigation';
import CallPrompt from '@/components/CallPrompt';

// Rust opens this page in the meeting-detection panels (call_windows.rs).
function CallPromptContent() {
  const params = useSearchParams();
  if (params.get('mode') === 'end') {
    return (
      <CallPrompt
        mode="end"
        meetingId={params.get('meetingId')}
        folderPath={params.get('folderPath')}
        title={params.get('title') ?? ''}
        error={params.get('error')}
      />
    );
  }
  return <CallPrompt mode="start" name={params.get('name') ?? ''} />;
}

export default function CallPromptPage() {
  return (
    <Suspense>
      <CallPromptContent />
    </Suspense>
  );
}
