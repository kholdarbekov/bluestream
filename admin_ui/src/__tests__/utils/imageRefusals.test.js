import { IMAGE_REFUSAL_CODES, IMAGE_REFUSAL_KEYS, imageRefusalText } from '../../utils/imageRefusals';
import { loadUiCatalog, uiT } from '../../testing/seededUiCatalog';

const refusal = (code, details = {}) => ({ response: { status: 400, data: { data: { error_code: code, details } } } });

const CASES = [
  [refusal('FILE_TYPE_NOT_ALLOWED', { allowed_types: ['png', 'jpg'] }), 'png, jpg'],
  [refusal('FILE_CONTENT_MISMATCH', { extension: 'jpg' }), '.jpg'],
  [refusal('FILE_TOO_LARGE', { max_mb: 10 }), '10'],
  [refusal('IMAGE_TOO_MANY_PIXELS', { max_megapixels: 50 }), '50'],
  [refusal('IMAGE_UNREADABLE'), ''],
];

const catalog = loadUiCatalog(IMAGE_REFUSAL_KEYS);

describe('imageRefusalText', () => {
  it('covers every code the upload endpoint answers', () => {
    expect(CASES.map(([error]) => error.response.data.data.error_code)).toEqual(IMAGE_REFUSAL_CODES);
  });

  it.each(['en', 'uz', 'ru'])('words every refusal from its seeded row (%s)', (language) => {
    const t = uiT(catalog, language);
    const english = uiT(catalog, 'en');
    CASES.forEach(([error, value]) => {
      const text = imageRefusalText(t, error);
      expect(text).toContain(value);
      expect(text).not.toMatch(/\{\{|ui\./);
      if (language !== 'en') expect(text).not.toBe(imageRefusalText(english, error));
    });
  });

  it('leaves any other failure to its caller', () => {
    expect(imageRefusalText((key) => key, new Error('timeout'))).toBeNull();
    expect(imageRefusalText((key) => key, refusal('SOMETHING_ELSE'))).toBeNull();
  });
});
