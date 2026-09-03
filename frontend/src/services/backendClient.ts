/**
 * Frontend infrastructure boundary for the backend API.
 *
 * Views and composables depend on this factory instead of constructing the
 * transport client themselves.  It keeps base URL, credentials and future
 * transport replacement out of presentation code.
 */
import { ApiClient } from "../api";

export interface BackendClientFactory {
  create(baseUrl: string, legacyCredential?: string): ApiClient;
}

export const backendClientFactory: BackendClientFactory = {
  create(baseUrl, legacyCredential = "") {
    return new ApiClient(baseUrl, legacyCredential);
  },
};
