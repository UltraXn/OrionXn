import { describe, expect, it } from 'vitest';
import fc from 'fast-check';
import {
  PRESET_OPTIONS,
  computeSpectrumBarHeight,
  isSensualPreset,
  parseOrionVoiceResponse,
  resolvePreset,
  shouldDispatchAudioBlob,
} from '../src/utils/voiceLogic';

const NUM_RUNS = 150;
const STRICT_AUDIO_URI_REGEX =
  /^data:audio\/mp3;base64,[A-Za-z0-9+/]+={0,2}$/;

describe('orion-voice voiceLogic property-based tests', () => {
  it('resolvePreset always returns a valid preset and is idempotent', () => {
    const validIds = new Set(PRESET_OPTIONS.map((p) => p.id));

    fc.assert(
      fc.property(fc.anything(), (rawId) => {
        const first = resolvePreset(rawId);
        const second = resolvePreset(first.id);
        expect(validIds.has(first.id)).toBe(true);
        expect(second).toEqual(first);
      }),
      { numRuns: NUM_RUNS },
    );

    for (const preset of PRESET_OPTIONS) {
      expect(resolvePreset(preset.id)).toEqual(preset);
      expect(isSensualPreset(preset.id)).toBe(preset.badge === 'Sensual');
    }
  });

  it('parseOrionVoiceResponse never throws and enforces strict data:audio/mp3;base64 URI invariant', () => {
    fc.assert(
      fc.property(fc.anything(), (payload) => {
        const parsed = parseOrionVoiceResponse(payload);
        expect(typeof parsed.userText).toBe('string');
        expect(typeof parsed.responseText).toBe('string');
        if (parsed.audioDataUri !== null) {
          expect(parsed.audioDataUri).toMatch(STRICT_AUDIO_URI_REGEX);
        }
      }),
      { numRuns: NUM_RUNS },
    );

    const validBase64Arb = fc
      .array(
        fc.constantFrom(
          ...'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'.split(
            '',
          ),
        ),
        { minLength: 1, maxLength: 40 },
      )
      .chain((chars) =>
        fc
          .constantFrom('', '=', '==')
          .map((pad) => `${chars.join('')}${pad}`),
      );

    fc.assert(
      fc.property(
        fc.string(),
        fc.string(),
        validBase64Arb,
        (userText, responseText, base64) => {
          const parsed = parseOrionVoiceResponse({
            user_text: userText,
            response_text: responseText,
            audio_base64: ` ${base64}\n `,
          });
          expect(parsed.userText).toBe(userText);
          expect(parsed.responseText).toBe(responseText);
          expect(parsed.audioDataUri).toBe(
            `data:audio/mp3;base64,${base64}`,
          );
          expect(parsed.audioDataUri).toMatch(STRICT_AUDIO_URI_REGEX);
        },
      ),
      { numRuns: NUM_RUNS },
    );

    for (const badAudio of [
      '',
      '   ',
      '<script>alert(1)</script>',
      'not-valid-base64!',
      'abc===',
      'data:audio/mp3;base64,AAAA',
    ]) {
      const parsed = parseOrionVoiceResponse({ audio_base64: badAudio });
      expect(parsed.audioDataUri).toBeNull();
    }
  });

  it('shouldDispatchAudioBlob rejects non-finite and <= 1000 byte sizes', () => {
    fc.assert(
      fc.property(
        fc.oneof(
          fc.double(),
          fc.integer(),
          fc.constant(Number.NaN),
          fc.constant(Number.POSITIVE_INFINITY),
          fc.constant(Number.NEGATIVE_INFINITY),
        ),
        (sizeBytes) => {
          const shouldSend = shouldDispatchAudioBlob(sizeBytes);
          expect(shouldSend).toBe(
            Number.isFinite(sizeBytes) && sizeBytes > 1000,
          );
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });

  it('computeSpectrumBarHeight always returns a finite number >= 4', () => {
    fc.assert(
      fc.property(
        fc.oneof(
          fc.double(),
          fc.integer(),
          fc.constant(Number.NaN),
          fc.constant(Number.POSITIVE_INFINITY),
          fc.constant(Number.NEGATIVE_INFINITY),
        ),
        fc.boolean(),
        fc.boolean(),
        (baseHeight, isSpeaking, isListening) => {
          const height = computeSpectrumBarHeight(
            baseHeight,
            isSpeaking,
            isListening,
          );
          expect(Number.isFinite(height)).toBe(true);
          expect(height).toBeGreaterThanOrEqual(4);
        },
      ),
      { numRuns: NUM_RUNS },
    );
  });
});
