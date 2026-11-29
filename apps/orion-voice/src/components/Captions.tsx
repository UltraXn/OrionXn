import React from 'react';
import { Icon } from '@iconify/react';
import { computeSpectrumBarHeight } from '../utils/voiceLogic';

export default function Captions({
  userText,
  assistantText,
  status,
  isVoicePlaying,
}) {
  const isSpeaking = status === 'speaking' || isVoicePlaying;
  const isListening = status === 'listening';

  return (
    <div className="captions-terminal">
      <div className="captions-meta">
        <div
          className={`captions-meta-tag ${isSpeaking ? 'assistant' : isListening ? 'user' : ''}`}
        >
          <Icon
            icon={
              isSpeaking
                ? 'solar:soundwave-bold'
                : isListening
                  ? 'solar:microphone-bold'
                  : 'solar:chat-round-line-bold'
            }
            width={14}
          />
          <span>
            {isSpeaking
              ? 'OrionXn Vocalizando'
              : isListening
                ? 'Capturando Voz...'
                : 'Transcripción en Vivo'}
          </span>
        </div>
        <span>
          {new Date().toLocaleTimeString([], {
            hour: '2-digit',
            minute: '2-digit',
            second: '2-digit',
          })}
        </span>
      </div>

      {/* Spectrum visualizer bars */}
      <div
        className={`spectrum-bars-row ${isSpeaking ? 'speaking' : isListening ? 'listening' : ''}`}
      >
        {[
          12, 24, 18, 28, 14, 30, 22, 16, 26, 18, 12, 22, 28, 16, 24, 14, 20,
          10,
        ].map((h, i) => {
          const dynamicHeight = computeSpectrumBarHeight(
            h,
            isSpeaking,
            isListening,
          );
          return (
            <div
              key={i}
              className="spectrum-bar"
              style={{
                height: `${dynamicHeight}px`,
                animationDelay: `${(i % 6) * 0.1}s`,
              }}
            />
          );
        })}
      </div>

      <div className={`captions-content ${isSpeaking ? 'speaking' : ''}`}>
        {assistantText ? (
          assistantText
        ) : userText ? (
          <span style={{ color: 'var(--accent-cyan)' }}>"{userText}"</span>
        ) : (
          <span className="empty">
            {status === 'thinking'
              ? 'Procesando engramas de voz...'
              : 'Toca el micrófono para comenzar a hablar con Orion...'}
          </span>
        )}
      </div>
    </div>
  );
}
