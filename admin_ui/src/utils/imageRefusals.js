import { apiErrorCode, apiErrorDetails } from './apiError';

// Why `POST /admin/upload/image` refused a photo (`upload_image`, business_app/api/admin.py), each worded by its seeded
// `ui.upload.error.*` row (scripts/seed_backend_translations.py). The inline English is the seeded `en`.
const COPY = {
  FILE_TYPE_NOT_ALLOWED: [
    'ui.upload.error.type_not_allowed',
    'This file type is not accepted. Use one of these: {{types}}.',
    (details) => ({ types: (details?.allowed_types || []).join(', ') }),
  ],
  FILE_CONTENT_MISMATCH: [
    'ui.upload.error.content_mismatch',
    'This file is named .{{extension}}, but it is a different kind of file inside. Open it and save it again as JPG or PNG.',
    (details) => ({ extension: details?.extension }),
  ],
  FILE_TOO_LARGE: [
    'ui.upload.error.too_large',
    'This file is too large. The limit is {{max}} MB.',
    (details) => ({ max: details?.max_mb }),
  ],
  IMAGE_TOO_MANY_PIXELS: [
    'ui.upload.error.too_many_pixels',
    'This photo has too many pixels. The limit is {{max}} megapixels. Make it smaller and try again.',
    (details) => ({ max: details?.max_megapixels }),
  ],
  IMAGE_UNREADABLE: [
    'ui.upload.error.unreadable',
    'This photo could not be opened. The file may be damaged.',
    () => ({}),
  ],
};

// The codes the caller words itself, so api.js does not toast the backend's English sentence beside its message.
export const IMAGE_REFUSAL_CODES = Object.keys(COPY);
export const IMAGE_REFUSAL_KEYS = Object.values(COPY).map(([key]) => key);

// The sentence for a refused photo, or null when the failure is anything else (a timeout, a server error).
export const imageRefusalText = (t, error) => {
  const code = apiErrorCode(error);
  if (!Object.hasOwn(COPY, code ?? '')) return null;
  const [key, defaultValue, values] = COPY[code]; // eslint-disable-line security/detect-object-injection
  return t(key, { defaultValue, ...values(apiErrorDetails(error)) });
};
