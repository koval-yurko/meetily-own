import { useState, useEffect, useCallback } from 'react';
import { listen } from '@tauri-apps/api/event';
import { toast } from 'sonner';
import type { TranscriptionErrorPayload } from '@/services/transcriptService';

/** sessionStorage flag: the live transcript of the current recording failed. */
export const TRANSCRIPTION_UNAVAILABLE_KEY = 'transcription_unavailable';

export type ModalType =
  | 'modelSettings'
  | 'deviceSettings'
  | 'errorAlert';

interface ModalState {
  modelSettings: boolean;
  deviceSettings: boolean;
  errorAlert: boolean;
}

interface ModalMessages {
  errorAlert: string;
}

interface UseModalStateReturn {
  modals: ModalState;
  messages: ModalMessages;
  showModal: (name: ModalType, message?: string) => void;
  hideModal: (name: ModalType) => void;
  hideAllModals: () => void;
}

/**
 * Custom hook for managing all modal state and event listeners.
 * Consolidates the modal useState calls and event listeners from page.tsx.
 *
 * Features:
 * - Unified modal state management
 * - Event listeners for transcription errors and an unavailable live transcript
 */
export function useModalState(): UseModalStateReturn {
  // Modal visibility state
  const [modals, setModals] = useState<ModalState>({
    modelSettings: false,
    deviceSettings: false,
    errorAlert: false,
  });

  // Modal messages
  const [messages, setMessages] = useState<ModalMessages>({
    errorAlert: '',
  });

  // Show modal with optional message
  const showModal = useCallback((name: ModalType, message?: string) => {
    setModals(prev => ({ ...prev, [name]: true }));

    // Set message if provided
    if (message && name === 'errorAlert') {
      setMessages(prev => ({ ...prev, [name]: message }));
    }
  }, []);

  // Hide modal and clear its message
  const hideModal = useCallback((name: ModalType) => {
    setModals(prev => ({ ...prev, [name]: false }));

    // Clear message when closing
    if (name === 'errorAlert') {
      setMessages(prev => ({ ...prev, [name]: '' }));
    }
  }, []);

  // Hide all modals
  const hideAllModals = useCallback(() => {
    setModals({
      modelSettings: false,
      deviceSettings: false,
      errorAlert: false,
    });
    setMessages({
      errorAlert: '',
    });
  }, []);

  // Set up transcription error listener for model loading failures
  useEffect(() => {
    let unlistenFn: (() => void) | undefined;

    const setupTranscriptionErrorListener = async () => {
      try {
        console.log('Setting up transcription-error listener...');
        unlistenFn = await listen<TranscriptionErrorPayload>('transcription-error', (event) => {
          console.log('Transcription error received:', event.payload);
          toast.error('', {
            description: event.payload.userMessage,
            duration: 5000,
          });
        });
        console.log('Transcription error listener setup complete');
      } catch (error) {
        console.error('Failed to setup transcription error listener:', error);
      }
    };

    setupTranscriptionErrorListener();

    return () => {
      console.log('Cleaning up transcription error listener...');
      if (unlistenFn) {
        unlistenFn();
      }
    };
  }, [showModal]);

  // The live STT (sidecar or service) failed: the recording continues and saves; the stop flow
  // then offers a re-transcription through the batch API (useRecordingStop).
  useEffect(() => {
    const unlisten = listen<{ kind: string; message: string }>('transcription-unavailable', (event) => {
      sessionStorage.setItem(TRANSCRIPTION_UNAVAILABLE_KEY, '1');
      toast.warning('Transcription unavailable', {
        description: `${event.payload.message} The recording continues; you can re-transcribe it after you stop.`,
        duration: 10000,
      });
    });
    return () => {
      unlisten.then(fn => fn());
    };
  }, []);

  return {
    modals,
    messages,
    showModal,
    hideModal,
    hideAllModals,
  };
}
