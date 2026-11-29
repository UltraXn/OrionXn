import React, { useState, useEffect, useRef } from 'react';
import { DiscordSDK } from '@discord/embedded-app-sdk';
import { Icon, addCollection, type IconifyJSON } from '@iconify/react';
import solarIcons from '@iconify-json/solar/icons.json';

import AudioOrb from './components/AudioOrb';
import VoiceSelector from './components/VoiceSelector';
import Captions from './components/Captions';
import {
  isSensualPreset,
  parseOrionVoiceResponse,
  shouldDispatchAudioBlob,
} from './utils/voiceLogic';

// Registrar colección Solar para renderizado offline instantáneo
addCollection(solarIcons as unknown as IconifyJSON);

const API_ENDPOINT = 'https://panel.crystaltidessmp.net/orion/api/voice/talk';
// Se inyecta en el build. Todo lo que llega al navegador es público: usa un token propio y limitado
// para voz, nunca la clave maestra del gateway.
const AUTH_TOKEN = process.env.NEXT_PUBLIC_ORION_VOICE_TOKEN ?? '';

export default function App() {
  // Referencia de Discord SDK y Plataforma
  const discordSdkRef = useRef(null);

  // Estados del Flujo de Voz
  const [status, setStatus] = useState('idle'); // 'idle' | 'listening' | 'thinking' | 'speaking'
  const [activePreset, setActivePreset] = useState('normal');
  const [userText, setUserText] = useState('');
  const [assistantText, setAssistantText] = useState('');
  const [isHandsFree, setIsHandsFree] = useState(false);
  const [showTextDrawer, setShowTextDrawer] = useState(false);
  const [textInput, setTextInput] = useState('');
  const [isMuted, setIsMuted] = useState(false);

  // Toasts
  const [toasts, setToasts] = useState([]);

  // Refs de Audio
  const mediaRecorderRef = useRef(null);
  const audioChunksRef = useRef([]);
  const activeAudioRef = useRef(null);
  const handsFreeLoopRef = useRef(false);

  const showToast = (message, type = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, message, type }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3500);
  };

  // 1. Inicializar Discord SDK si corre dentro de Discord
  useEffect(() => {
    const queryParams = new URLSearchParams(window.location.search);
    const inIframe = window.self !== window.top || queryParams.has('frame_id');

    const initSdk = async () => {
      try {
        const sdk = new DiscordSDK('466739420553281565');
        await sdk.ready();
        discordSdkRef.current = sdk;
        showToast('Discord Embedded SDK sincronizado', 'success');
      } catch (e) {
        // Ejecución en navegador estándar / standalone
        console.debug('Ejecutando en modo Web Standalone:', e);
      }
    };

    if (inIframe) {
      initSdk();
    }
  }, []);

  // 2. Grabar Audio desde Micrófono
  const startRecording = async () => {
    if (status === 'listening' || status === 'thinking') return;

    // Detener cualquier audio previo
    if (activeAudioRef.current) {
      activeAudioRef.current.pause();
      activeAudioRef.current = null;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
        },
      });

      audioChunksRef.current = [];
      const recorder = new MediaRecorder(stream);
      mediaRecorderRef.current = recorder;

      recorder.ondataavailable = (e) => {
        if (e.data && e.data.size > 0) {
          audioChunksRef.current.push(e.data);
        }
      };

      recorder.onstop = async () => {
        const audioBlob = new Blob(audioChunksRef.current, {
          type: 'audio/webm',
        });
        // Apagar tracks de audio
        stream.getTracks().forEach((t) => t.stop());

        if (shouldDispatchAudioBlob(audioBlob.size)) {
          await dispatchAudioToOrion(audioBlob);
        } else {
          setStatus('idle');
        }
      };

      recorder.start();
      setStatus('listening');
    } catch (err) {
      console.error('Error accediendo al micrófono:', err);
      showToast('Permiso de micrófono denegado', 'warning');
      setStatus('idle');
    }
  };

  const stopRecording = () => {
    if (
      mediaRecorderRef.current &&
      mediaRecorderRef.current.state === 'recording'
    ) {
      mediaRecorderRef.current.stop();
      setStatus('thinking');
    }
  };

  // 3. Enviar Audio o Texto a Orion en OCI
  const dispatchAudioToOrion = async (audioBlob) => {
    setStatus('thinking');
    try {
      const formData = new FormData();
      formData.append('audio', audioBlob, 'speech.webm');
      formData.append('preset', activePreset);
      formData.append('user_name', 'Nero');

      const response = await fetch(API_ENDPOINT, {
        method: 'POST',
        headers: {
          Authorization: `Bearer ${AUTH_TOKEN}`,
        },
        body: formData,
      });

      if (!response.ok) {
        throw new Error(`HTTP Error ${response.status}`);
      }

      const data = await response.json();
      handleOrionResponse(data);
    } catch (e) {
      console.error('Error en /api/voice/talk:', e);
      showToast('Error de comunicación con Orion OCI', 'warning');
      setStatus('idle');
    }
  };

  const dispatchTextToOrion = async (textToSend) => {
    if (!textToSend.trim()) return;
    setStatus('thinking');
    setUserText(textToSend);
    setTextInput('');

    try {
      const response = await fetch(API_ENDPOINT, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          Authorization: `Bearer ${AUTH_TOKEN}`,
        },
        body: JSON.stringify({
          text: textToSend,
          preset: activePreset,
          user_name: 'Nero',
        }),
      });

      if (!response.ok) {
        throw new Error(`HTTP Error ${response.status}`);
      }

      const data = await response.json();
      handleOrionResponse(data);
    } catch (e) {
      console.error('Error en texto /api/voice/talk:', e);
      showToast('Error procesando respuesta', 'warning');
      setStatus('idle');
    }
  };

  // 4. Reproducir Audio de Respuesta
  const handleOrionResponse = (data: unknown) => {
    const parsed = parseOrionVoiceResponse(data);
    setUserText(parsed.userText);
    setAssistantText(parsed.responseText);

    if (parsed.audioDataUri && !isMuted) {
      const audio = new Audio(parsed.audioDataUri);
      activeAudioRef.current = audio;

      audio.onplay = () => setStatus('speaking');
      audio.onended = () => {
        setStatus('idle');
        activeAudioRef.current = null;
        if (handsFreeLoopRef.current) {
          setTimeout(startRecording, 600);
        }
      };
      audio.onerror = () => {
        setStatus('idle');
        activeAudioRef.current = null;
      };

      audio.play().catch((e) => {
        console.warn('Autoplay bloqueado:', e);
        setStatus('idle');
      });
    } else {
      setStatus('idle');
    }
  };

  const toggleHandsFree = () => {
    const next = !isHandsFree;
    setIsHandsFree(next);
    handsFreeLoopRef.current = next;
    showToast(
      next ? 'Modo Manos Libres Activado' : 'Modo Push-To-Talk',
      'info',
    );
    if (next && status === 'idle') {
      startRecording();
    }
  };

  const toggleMute = () => {
    setIsMuted(!isMuted);
    if (!isMuted && activeAudioRef.current) {
      activeAudioRef.current.pause();
    }
    showToast(!isMuted ? 'Audio Silenciado' : 'Audio Activado', 'info');
  };

  const isSensual = isSensualPreset(activePreset);

  return (
    <div className="app-root">
      {/* Toast Notifications Stack */}
      <div className="toast-container">
        {toasts.map((t) => (
          <div key={t.id} className={`toast-card toast-${t.type}`}>
            <div className="toast-dot" />
            <span>{t.message}</span>
          </div>
        ))}
      </div>

      {/* Header — Consistent with Cinema & Orion Hub */}
      <header className="app-header">
        <div className="brand-badge">
          <div className="eye-brand-wrap">
            <img
              src="/orion-eye.png"
              alt="Orion Eye"
              className="brand-eye-img"
            />
          </div>
          <div>
            <h1 className="brand-title">
              ORION<span>XN</span>
            </h1>
            <div className="brand-tag">Voice Sanctuary • Neural Room</div>
          </div>
        </div>

        <div className="header-actions">
          <div className={`sync-health-pill ${status}`}>
            <div className={`pulse-dot ${status}`} />
            <span>
              {status === 'speaking'
                ? 'VOCALIZANDO'
                : status === 'listening'
                  ? 'ESCUCHANDO'
                  : status === 'thinking'
                    ? 'PENSANDO'
                    : 'ENLACE ACTIVO'}
            </span>
          </div>

          <button
            className={`btn-icon-subtle ${isMuted ? 'active' : ''}`}
            onClick={toggleMute}
            title={isMuted ? 'Desilenciar Audio' : 'Silenciar Audio'}
            type="button"
          >
            <Icon
              icon={
                isMuted ? 'solar:volume-cross-bold' : 'solar:volume-loud-bold'
              }
              width={18}
            />
          </button>
        </div>
      </header>

      {/* Main Stage */}
      <main className="voice-stage-main">
        <div className="sanctuary-chamber glass-panel">
          {/* Interactive Celestial Audio Orb */}
          <AudioOrb
            status={status}
            isVoicePlaying={status === 'speaking'}
            isSensual={isSensual}
            onClick={status === 'listening' ? stopRecording : startRecording}
          />

          {/* Tactical HUD Captions */}
          <Captions
            userText={userText}
            assistantText={assistantText}
            status={status}
            isVoicePlaying={status === 'speaking'}
          />
        </div>

        {/* Bottom Glass Control Deck */}
        <section className="control-deck glass-panel">
          {/* Preset Selector */}
          <VoiceSelector
            activePreset={activePreset}
            onSelectPreset={(p) => {
              setActivePreset(p);
              showToast(`Perfil cambiado a ${p}`, 'info');
            }}
          />

          {/* Master Action Controls */}
          <div className="action-controls-row">
            <button
              className={`btn-talk-master ${status === 'listening' ? 'recording' : 'idle'}`}
              onMouseDown={!isHandsFree ? startRecording : undefined}
              onMouseUp={!isHandsFree ? stopRecording : undefined}
              onTouchStart={!isHandsFree ? startRecording : undefined}
              onTouchEnd={!isHandsFree ? stopRecording : undefined}
              onClick={
                isHandsFree
                  ? status === 'listening'
                    ? stopRecording
                    : startRecording
                  : undefined
              }
              disabled={status === 'thinking'}
              type="button"
            >
              <Icon
                icon={
                  status === 'listening'
                    ? 'solar:stop-circle-bold'
                    : 'solar:microphone-3-bold'
                }
                width={22}
              />
              <span>
                {status === 'listening'
                  ? 'Soltar para Enviar'
                  : status === 'thinking'
                    ? 'Orion está pensando...'
                    : status === 'speaking'
                      ? 'Interrumpir / Hablar'
                      : isHandsFree
                        ? 'Toca para Hablar'
                        : 'Mantén presionado para hablar'}
              </span>
            </button>

            {/* Hands-Free Button */}
            <button
              className={`btn-control-secondary ${isHandsFree ? 'active' : ''}`}
              onClick={toggleHandsFree}
              title={
                isHandsFree ? 'Desactivar Manos Libres' : 'Activar Manos Libres'
              }
              type="button"
            >
              <Icon icon="solar:headphones-round-sound-bold" width={20} />
            </button>

            {/* Text Drawer Toggle */}
            <button
              className={`btn-control-secondary ${showTextDrawer ? 'active' : ''}`}
              onClick={() => setShowTextDrawer(!showTextDrawer)}
              title="Abrir teclado de texto"
              type="button"
            >
              <Icon icon="solar:keyboard-bold" width={20} />
            </button>
          </div>

          {/* Keyboard / Text Input Drawer */}
          {showTextDrawer && (
            <form
              className="text-drawer-row"
              onSubmit={(e) => {
                e.preventDefault();
                dispatchTextToOrion(textInput);
              }}
            >
              <input
                type="text"
                className="text-drawer-input"
                placeholder="Escribe algo para que Orion te responda por voz..."
                value={textInput}
                onChange={(e) => setTextInput(e.target.value)}
                disabled={status === 'thinking'}
              />
              <button
                type="submit"
                className="text-drawer-send"
                disabled={!textInput.trim() || status === 'thinking'}
              >
                <Icon icon="solar:plain-bold" width={16} />
              </button>
            </form>
          )}
        </section>
      </main>
    </div>
  );
}
