export interface PresetOption {
  readonly id: string;
  readonly name: string;
  readonly badge: 'Normal' | 'Sensual';
  readonly flag: string;
  readonly desc: string;
}

export interface ParsedOrionVoiceResponse {
  readonly userText: string;
  readonly responseText: string;
  readonly audioDataUri: string | null;
}

export const PRESET_OPTIONS: readonly PresetOption[] = [
  {
    id: 'normal',
    name: 'Lorenzo',
    badge: 'Normal',
    flag: '🇨🇱',
    desc: 'Chileno natural y técnico',
  },
  {
    id: 'sensual_salome',
    name: 'Salomé',
    badge: 'Sensual',
    flag: '🇨🇴',
    desc: 'Dulce, melosa y coqueta',
  },
  {
    id: 'sensual_dalia',
    name: 'Dalia',
    badge: 'Sensual',
    flag: '🇲🇽',
    desc: 'Cálida, suave y envolvente',
  },
  {
    id: 'sensual_elvira',
    name: 'Elvira',
    badge: 'Sensual',
    flag: '🇪🇸',
    desc: 'Profunda, madura y dominante',
  },
  {
    id: 'sensual_catalina',
    name: 'Catalina',
    badge: 'Sensual',
    flag: '🇨🇱',
    desc: 'Chilena suave y cercana',
  },
  {
    id: 'sensual_alvaro',
    name: 'Álvaro',
    badge: 'Sensual',
    flag: '🇪🇸',
    desc: 'Locutor nocturno de medianoche',
  },
];

const STRICT_BASE64_REGEX = /^[A-Za-z0-9+/]+={0,2}$/;
const MIN_AUDIO_BLOB_BYTES = 1000;
const MIN_BAR_HEIGHT_PX = 4;

export function resolvePreset(id: unknown): PresetOption {
  if (typeof id === 'string') {
    const matched = PRESET_OPTIONS.find((preset) => preset.id === id);
    if (matched) return matched;
  }
  return PRESET_OPTIONS[0];
}

export function isSensualPreset(id: string): boolean {
  return typeof id === 'string' && id.startsWith('sensual');
}

export function parseOrionVoiceResponse(
  payload: unknown,
): ParsedOrionVoiceResponse {
  if (payload === null || typeof payload !== 'object' || Array.isArray(payload)) {
    return { userText: '', responseText: '', audioDataUri: null };
  }

  const record = payload as Record<string, unknown>;
  const userText =
    typeof record.user_text === 'string' ? record.user_text : '';
  const responseText =
    typeof record.response_text === 'string' ? record.response_text : '';

  let audioDataUri: string | null = null;
  if (typeof record.audio_base64 === 'string') {
    const cleaned = record.audio_base64.replace(/\s+/g, '');
    if (cleaned.length > 0 && STRICT_BASE64_REGEX.test(cleaned)) {
      audioDataUri = `data:audio/mp3;base64,${cleaned}`;
    }
  }

  return { userText, responseText, audioDataUri };
}

export function shouldDispatchAudioBlob(sizeBytes: number): boolean {
  return Number.isFinite(sizeBytes) && sizeBytes > MIN_AUDIO_BLOB_BYTES;
}

export function computeSpectrumBarHeight(
  baseHeight: number,
  isSpeaking: boolean,
  isListening: boolean,
): number {
  if (!Number.isFinite(baseHeight)) return MIN_BAR_HEIGHT_PX;
  if (isSpeaking) return Math.max(MIN_BAR_HEIGHT_PX, Math.round(baseHeight));
  if (isListening) {
    return Math.max(MIN_BAR_HEIGHT_PX, Math.round(baseHeight * 0.5));
  }
  return MIN_BAR_HEIGHT_PX;
}
