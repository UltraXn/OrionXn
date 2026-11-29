import React from 'react';
import {
  PRESET_OPTIONS,
  isSensualPreset,
  resolvePreset,
} from '../utils/voiceLogic';

export { PRESET_OPTIONS };

export default function VoiceSelector({ activePreset, onSelectPreset }) {
  const currentPreset = resolvePreset(activePreset);

  return (
    <div className="preset-selector-container">
      <div className="preset-label-row">
        <span>Perfil Acústico</span>
        <span>{currentPreset.desc}</span>
      </div>
      <div className="presets-track">
        {PRESET_OPTIONS.map((preset) => {
          const isActive = activePreset === preset.id;
          const isSensual = isSensualPreset(preset.id);
          return (
            <button
              key={preset.id}
              className={`preset-chip ${isActive ? 'active' : ''} ${isSensual ? 'sensual' : ''}`}
              onClick={() => onSelectPreset(preset.id)}
              type="button"
            >
              <span>{preset.flag}</span>
              <span>{preset.name}</span>
              <span className="preset-chip-badge">{preset.badge}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}
