/**
 * Storage Service
 *
 * Handles all meeting storage and retrieval Tauri backend calls (SQLite persistence).
 * Pure 1-to-1 wrapper - no error handling changes, exact same behavior as direct invoke calls.
 */

import { Transcript } from '@/types';
import { backendFetch, jsonBody } from '@/services/backendService';

interface SaveMeetingResponse {
  meeting_id: string;
}

interface Meeting {
  id: string;
  title: string;
  [key: string]: any; // Allow additional properties from backend
}

/**
 * Storage Service
 * Singleton service for managing meeting storage operations
 */
class StorageService {
  /**
   * Save meeting transcript to SQLite database
   * @param meetingTitle - Title of the meeting
   * @param transcripts - Array of transcript segments
   * @param folderPath - Optional folder path for audio file
   * @param keepTitle - True: the AI summary never renames the meeting
   * @returns Promise with { meeting_id: string }
   */
  async saveMeeting(
    meetingTitle: string,
    transcripts: Transcript[],
    folderPath: string | null,
    keepTitle = false
  ): Promise<SaveMeetingResponse> {
    return backendFetch<SaveMeetingResponse>('/meetings', jsonBody('POST', { meeting_title: meetingTitle, transcripts, folder_path: folderPath, keep_title: keepTitle }));
  }

  async renameMeeting(meetingId: string, title: string): Promise<void> {
    await backendFetch(`/meetings/${encodeURIComponent(meetingId)}`, jsonBody('PATCH', { title }));
  }

  async deleteMeeting(meetingId: string): Promise<void> {
    await backendFetch(`/meetings/${encodeURIComponent(meetingId)}`, { method: 'DELETE' });
  }

  /**
   * Get meeting details by ID
   * @param meetingId - ID of the meeting to fetch
   * @returns Promise with meeting details
   */
  async getMeeting(meetingId: string): Promise<Meeting> {
    return backendFetch<Meeting>(`/meetings/${encodeURIComponent(meetingId)}`);
  }
}

// Export singleton instance
export const storageService = new StorageService();
