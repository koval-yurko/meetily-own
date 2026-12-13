'use client';

import { createContext, useContext, ReactNode } from 'react';

/** Import and a recording share the STT service and the meeting list: 1 at a time. */
export const IMPORT_BLOCKED_WHILE_RECORDING = 'Stop the recording to import an audio file.';

interface ImportDialogContextType {
  openImportDialog: (filePath?: string | null) => void;
}

const ImportDialogContext = createContext<ImportDialogContextType | null>(null);

export const useImportDialog = () => {
  const ctx = useContext(ImportDialogContext);
  if (!ctx) throw new Error('useImportDialog must be used within ImportDialogProvider');
  return ctx;
};

interface ImportDialogProviderProps {
  children: ReactNode;
  onOpen: (filePath?: string | null) => void;
}

export function ImportDialogProvider({ children, onOpen }: ImportDialogProviderProps) {
  return (
    <ImportDialogContext.Provider value={{ openImportDialog: onOpen }}>
      {children}
    </ImportDialogContext.Provider>
  );
}
