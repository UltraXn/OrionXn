import React, { useState, useEffect, useRef } from 'react';
import { DiscordSDK } from '@discord/embedded-app-sdk';
import { Icon, addCollection, type IconifyJSON } from '@iconify/react';
import solarIcons from '@iconify-json/solar/icons.json';
import Hls from 'hls.js';

// Pre-registrar colección completa de iconos Solar para renderizado offline instantáneo
addCollection(solarIcons as unknown as IconifyJSON);

// Helpers to detect media sources
function parseYouTubeId(url) {
  if (!url) return null;
  const regExp = /^.*(youtu.be\/|v\/|u\/\w\/|embed\/|watch\?v=|&v=)([^#&?]*).*/;
  const match = url.match(regExp);
  return match && match[2].length === 11 ? match[2] : null;
}

function parseTwitchChannel(url) {
  if (!url) return null;
  const match = url.match(/twitch\.tv\/([a-zA-Z0-9_]+)/);
  return match ? match[1] : null;
}

function isDirectVideoUrl(url) {
  if (!url) return false;
  const lower = url.toLowerCase().split('?')[0];
  return (
    lower.endsWith('.mp4') ||
    lower.endsWith('.m3u8') ||
    lower.endsWith('.webm') ||
    lower.endsWith('.ogg') ||
    lower.endsWith('.mov') ||
    url.includes('.m3u8')
  );
}

export default function App() {
  // Discord SDK & Context
  const [discordSdk, setDiscordSdk] = useState(null);
  const [channelId, setChannelId] = useState('');
  const [guildId, setGuildId] = useState('');
  const [isDiscordIframe, setIsDiscordIframe] = useState(false);

  // Media Player State
  const [streamUrl, setStreamUrl] = useState('');
  const [youtubeId, setYoutubeId] = useState(null);
  const [twitchChannel, setTwitchChannel] = useState(null);
  const [isWebEmbed, setIsWebEmbed] = useState(false);
  const [activeMediaTitle, setActiveMediaTitle] = useState('');
  const [activeCover, setActiveCover] = useState('');
  const [activeEpisode, setActiveEpisode] = useState(1);
  const [isPlaying, setIsPlaying] = useState(false);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [volume, setVolume] = useState(0.85);
  const [isMuted, setIsMuted] = useState(false);
  const [playbackSpeed, setPlaybackSpeed] = useState(1);
  const [isCinemaMode, setIsCinemaMode] = useState(false);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const [isBuffering, setIsBuffering] = useState(false);
  const [showMobileControls, setShowMobileControls] = useState(true);
  const [osdMessage, setOsdMessage] = useState(null);
  const [showShortcutsModal, setShowShortcutsModal] = useState(false);
  const [isScrubbing, setIsScrubbing] = useState(false);
  const [hoverTime, setHoverTime] = useState(null);
  const [hoverPos, setHoverPos] = useState(0);

  // Anime Search & Selection
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState([]);
  const [seasonFilter, setSeasonFilter] = useState('ALL');
  const [selectedAnime, setSelectedAnime] = useState(null);
  const [isSearching, setIsSearching] = useState(false);
  const [isLoadingEpisode, setIsLoadingEpisode] = useState(false);

  // Notifications
  const [toasts, setToasts] = useState([]);

  const videoRef = useRef(null);
  const hlsRef = useRef(null);
  const osdTimerRef = useRef(null);
  const progressTrackRef = useRef(null);

  // Toast Notification System
  const showToast = (message, type = 'info') => {
    const id = Date.now() + Math.random();
    setToasts((prev) => [...prev, { id, message, type }]);
    setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 3500);
  };

  // On-Screen Display (OSD) HUD Feedback
  const triggerOSD = (iconName, text) => {
    if (osdTimerRef.current) clearTimeout(osdTimerRef.current);
    setOsdMessage({ icon: iconName, text });
    osdTimerRef.current = setTimeout(() => {
      setOsdMessage(null);
    }, 1200);
  };

  // 1. Initialize Discord SDK
  useEffect(() => {
    const queryParams = new URLSearchParams(window.location.search);
    const inIframe = window.self !== window.top || queryParams.has('frame_id');
    setIsDiscordIframe(inIframe);

    const detectedChannelId = queryParams.get('channel_id') || '';
    const detectedGuildId = queryParams.get('guild_id') || '';
    setChannelId(detectedChannelId);
    setGuildId(detectedGuildId);

    async function initSDK() {
      if (inIframe) {
        try {
          const clientId = queryParams.get('client_id') || '466739420553281565';
          const sdk = new DiscordSDK(clientId);
          await sdk.ready();
          setDiscordSdk(sdk);
          if (sdk.channelId) setChannelId(sdk.channelId);
          if (sdk.guildId) setGuildId(sdk.guildId);
        } catch (e) {
          console.warn('SDK Handshake Fallback:', e);
        }
      }

      if (queryParams.has('src')) {
        const directSrc = decodeURIComponent(queryParams.get('src'));
        const directTitle = decodeURIComponent(
          queryParams.get('title') || 'Stream Directo',
        );
        loadStream(directSrc, directTitle);
      }
    }

    initSDK();
  }, []);

  // 2. Poll Room State from Cloudflare Pages API backed by Cloudflare KV
  useEffect(() => {
    const roomKey = channelId || 'global';

    const fetchRoomState = async () => {
      try {
        const res = await fetch(`/api/room/${roomKey}?_t=${Date.now()}`);
        if (res.ok) {
          const data = await res.json();
          if (data && data.streamUrl && !data.streamUrl.startsWith('blob:')) {
            if (data.streamUrl !== streamUrl) {
              loadStream(
                data.streamUrl,
                data.title || 'Transmisión en Vivo',
                data.cover || '',
                data.episode || 1,
                false,
              );
              showToast(`Sincronizado: ${data.title || 'Stream'}`, 'info');
            }
          } else if (streamUrl && data && data.streamUrl === '') {
            // Room was cleared
            setStreamUrl('');
            setYoutubeId(null);
            setTwitchChannel(null);
            setActiveMediaTitle('');
            setIsPlaying(false);
          }
        }
      } catch (err) {
        // Polling fallback
      }
    };

    fetchRoomState();
    const interval = setInterval(fetchRoomState, 2000);
    return () => clearInterval(interval);
  }, [channelId, streamUrl]);

  // 3. Search Anime in Real-time
  const handleSearch = async (e) => {
    e.preventDefault();
    if (!searchQuery.trim()) return;

    setIsSearching(true);
    setSelectedAnime(null);
    try {
      const res = await fetch(
        `/api/search?q=${encodeURIComponent(searchQuery)}`,
      );
      if (res.ok) {
        const data = await res.json();
        setSearchResults(data.results || []);
        if (!data.results || data.results.length === 0) {
          showToast('No se encontraron animes con ese nombre', 'warning');
        }
      }
    } catch (err) {
      showToast('Error al buscar anime', 'error');
    } finally {
      setIsSearching(false);
    }
  };

  // 4. Play a Specific Anime Episode via Cloudflare API
  const playAnimeEpisode = async (anime, epNum) => {
    setIsLoadingEpisode(true);
    showToast(`Obteniendo episodio ${epNum} de ${anime.title}...`, 'info');
    try {
      const romajiQuery = anime.romajiTitle
        ? `&romaji=${encodeURIComponent(anime.romajiTitle)}`
        : '';
      const seasonQuery = anime.seasonNumber
        ? `&season=${encodeURIComponent(anime.seasonNumber)}`
        : '';
      const res = await fetch(
        `/api/stream?title=${encodeURIComponent(anime.title)}&slug=${encodeURIComponent(anime.slug || '')}${romajiQuery}${seasonQuery}&episode=${epNum}`,
      );
      if (res.ok) {
        const data = await res.json();
        if (data && data.streamUrl) {
          loadStream(
            data.streamUrl,
            `${anime.title} - Ep. ${epNum}`,
            anime.image,
            epNum,
            true,
          );
          showToast(`¡Reproduciendo Ep. ${epNum}!`, 'success');
          return;
        }
      }
      showToast(
        `No se encontró el stream directo para el Ep. ${epNum}`,
        'warning',
      );
    } catch (err) {
      showToast('Error al conectar con el stream de anime', 'error');
    } finally {
      setIsLoadingEpisode(false);
    }
  };

  // 5. Toggle Mute
  const toggleMute = () => {
    if (!videoRef.current) return;
    const nextMuted = !isMuted;
    setIsMuted(nextMuted);
    videoRef.current.muted = nextMuted;
    triggerOSD(
      nextMuted
        ? 'solar:volume-cross-bold-duotone'
        : volume < 0.5
          ? 'solar:volume-small-bold-duotone'
          : 'solar:volume-loud-bold-duotone',
      nextMuted ? 'Silenciado' : `${Math.round(volume * 100)}%`,
    );
  };

  // 6. Volume Adjustment Helper
  const adjustVolume = (delta) => {
    if (!videoRef.current) return;
    const newVol = Math.min(Math.max(volume + delta, 0), 1);
    setVolume(newVol);
    videoRef.current.volume = newVol;
    if (newVol > 0 && isMuted) {
      setIsMuted(false);
      videoRef.current.muted = false;
    }
    triggerOSD(
      newVol === 0
        ? 'solar:volume-cross-bold-duotone'
        : newVol < 0.5
          ? 'solar:volume-small-bold-duotone'
          : 'solar:volume-loud-bold-duotone',
      `${Math.round(newVol * 100)}%`,
    );
  };

  // 7. Seek Delta Helper
  const seekDelta = (seconds) => {
    if (!videoRef.current || !duration) return;
    const newTime = Math.min(
      Math.max(videoRef.current.currentTime + seconds, 0),
      duration,
    );
    videoRef.current.currentTime = newTime;
    setCurrentTime(newTime);
    triggerOSD(
      seconds > 0
        ? 'solar:forward-10-seconds-bold'
        : 'solar:replay-10-seconds-bold',
      `${seconds > 0 ? '+' : ''}${seconds}s (${formatTime(newTime)})`,
    );
  };

  // 7b. Scrubbing & Dragging Progress Engine (YouTube Style)
  const handleScrubStart = (e) => {
    if (!videoRef.current || !duration || !progressTrackRef.current) return;
    setIsScrubbing(true);
    const rect = progressTrackRef.current.getBoundingClientRect();
    const pos = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    const newTime = pos * duration;
    videoRef.current.currentTime = newTime;
    setCurrentTime(newTime);
  };

  useEffect(() => {
    const handleMouseMove = (e) => {
      if (
        !isScrubbing ||
        !progressTrackRef.current ||
        !duration ||
        !videoRef.current
      )
        return;
      const rect = progressTrackRef.current.getBoundingClientRect();
      const pos = Math.max(
        0,
        Math.min(1, (e.clientX - rect.left) / rect.width),
      );
      const newTime = pos * duration;
      videoRef.current.currentTime = newTime;
      setCurrentTime(newTime);
    };

    const handleMouseUp = () => {
      if (isScrubbing) {
        setIsScrubbing(false);
      }
    };

    if (isScrubbing) {
      window.addEventListener('mousemove', handleMouseMove);
      window.addEventListener('mouseup', handleMouseUp);
    }
    return () => {
      window.removeEventListener('mousemove', handleMouseMove);
      window.removeEventListener('mouseup', handleMouseUp);
    };
  }, [isScrubbing, duration]);

  const handleProgressMouseMove = (e) => {
    if (!progressTrackRef.current || !duration) return;
    const rect = progressTrackRef.current.getBoundingClientRect();
    const pos = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
    setHoverPos(pos * 100);
    setHoverTime(pos * duration);
  };

  const handleProgressMouseLeave = () => {
    setHoverTime(null);
  };

  // Mobile Touch Scrubbing Handlers (Android & iOS)
  const handleTouchScrub = (e) => {
    if (
      !videoRef.current ||
      !duration ||
      !progressTrackRef.current ||
      !e.touches ||
      !e.touches[0]
    )
      return;
    const rect = progressTrackRef.current.getBoundingClientRect();
    const clientX = e.touches[0].clientX;
    const pos = Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
    const newTime = pos * duration;
    videoRef.current.currentTime = newTime;
    setCurrentTime(newTime);
    setHoverPos(pos * 100);
    setHoverTime(newTime);
  };

  const handleTouchStart = (e) => {
    setIsScrubbing(true);
    handleTouchScrub(e);
  };

  const handleTouchEnd = () => {
    setIsScrubbing(false);
    setHoverTime(null);
  };

  // Mobile Double-Tap & Tap Gestures (YouTube Mobile Style)
  const lastTapRef = useRef({ time: 0, x: 0 });
  const controlsTimeoutRef = useRef(null);

  const triggerMobileControls = () => {
    setShowMobileControls(true);
    if (controlsTimeoutRef.current) clearTimeout(controlsTimeoutRef.current);
    controlsTimeoutRef.current = setTimeout(() => {
      if (isPlaying) {
        setShowMobileControls(false);
      }
    }, 3500);
  };

  const handleViewportTouchOrClick = (e) => {
    triggerMobileControls();
    const now = Date.now();
    const rect = e.currentTarget.getBoundingClientRect();
    const clientX =
      e.clientX ||
      (e.changedTouches && e.changedTouches[0]
        ? e.changedTouches[0].clientX
        : 0);
    const tapX = clientX - rect.left;
    const ratio = tapX / rect.width;

    if (
      now - lastTapRef.current.time < 320 &&
      Math.abs(tapX - lastTapRef.current.x) < 60
    ) {
      // Double tap detected
      if (ratio < 0.35) {
        seekDelta(-10);
      } else if (ratio > 0.65) {
        seekDelta(10);
      } else {
        togglePlay();
      }
      lastTapRef.current = { time: 0, x: 0 };
    } else {
      lastTapRef.current = { time: now, x: tapX };
    }
  };

  // 8. Play / Pause Toggle
  const togglePlay = () => {
    if (!videoRef.current) return;
    triggerMobileControls();
    if (isPlaying) {
      videoRef.current.pause();
      setIsPlaying(false);
      triggerOSD('solar:pause-bold', 'Pausado');
    } else {
      videoRef.current
        .play()
        .then(() => {
          setIsPlaying(true);
          triggerOSD('solar:play-bold', 'Reproduciendo');
        })
        .catch(() => {
          showToast('Haz clic para activar audio', 'warning');
        });
    }
  };

  // 9. Picture-in-Picture Toggle
  const togglePiP = async () => {
    if (!videoRef.current) return;
    try {
      if (document.pictureInPictureElement) {
        await document.exitPictureInPicture();
        triggerOSD('solar:pip-2-bold-duotone', 'PiP Desactivado');
      } else {
        await videoRef.current.requestPictureInPicture();
        triggerOSD('solar:pip-2-bold-duotone', 'PiP Activado');
      }
    } catch (err) {
      showToast(
        'Picture-in-Picture no disponible en este navegador',
        'warning',
      );
    }
  };

  // 10. Close / Reset Stream
  const closeStream = () => {
    setStreamUrl('');
    setYoutubeId(null);
    setTwitchChannel(null);
    setIsWebEmbed(false);
    setActiveMediaTitle('');
    setIsPlaying(false);
    setIsBuffering(false);
    if (videoRef.current) {
      videoRef.current.pause();
      videoRef.current.src = '';
    }
    const roomKey = channelId || 'global';
    fetch(`/api/room/${roomKey}`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ title: '', streamUrl: '', episode: 1 }),
    }).catch(() => {});
    showToast('Reproducción finalizada', 'info');
  };

  // 11. Load Stream (Supports YouTube, Twitch, Web Players & Direct Media Streams)
  const loadStream = (
    url,
    title = '',
    cover = '',
    episode = 1,
    broadcast = true,
  ) => {
    if (!url || !url.trim()) {
      showToast('Ingresa un link válido', 'warning');
      return;
    }
    const cleanUrl = url.trim();
    setStreamUrl(cleanUrl);
    setActiveMediaTitle(title || 'Video en Vivo');
    setActiveCover(cover);
    setActiveEpisode(episode);

    // Detect YouTube
    const ytId = parseYouTubeId(cleanUrl);
    setYoutubeId(ytId);

    // Detect Twitch
    const twitchCh = parseTwitchChannel(cleanUrl);
    setTwitchChannel(twitchCh);

    // Detect Direct Video File vs Web Player
    const directVideo = isDirectVideoUrl(cleanUrl);
    const isEmbedPlayer = !ytId && !twitchCh && !directVideo;
    setIsWebEmbed(isEmbedPlayer);

    if (ytId) {
      showToast('Cargando reproductor de YouTube', 'info');
      setIsBuffering(false);
    } else if (twitchCh) {
      showToast('Cargando transmisión de Twitch', 'info');
      setIsBuffering(false);
    } else if (isEmbedPlayer) {
      showToast('Cargando reproductor de anime', 'info');
      setIsBuffering(false);
    }

    if (broadcast && !cleanUrl.startsWith('blob:')) {
      const payload = {
        title:
          title ||
          (cleanUrl.includes('m3u8')
            ? `Anime - Episodio ${episode}`
            : 'Transmisión en Vivo'),
        streamUrl: cleanUrl,
        cover,
        episode,
        source: 'JKAnime HD',
        channelId: channelId || 'global',
        updatedAt: Date.now(),
      };
      const roomKey = channelId || 'global';
      fetch(`/api/room/${roomKey}`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      }).catch(() => {});
      if (channelId) {
        fetch('/api/room/global', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }).catch(() => {});
      }
    }
  };

  // 4b. Reactively Attach & Play Media Stream on DOM Video Element
  useEffect(() => {
    if (!streamUrl || youtubeId || twitchChannel || isWebEmbed) {
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
      return;
    }

    const video = videoRef.current;
    if (!video) return;

    if (hlsRef.current) {
      hlsRef.current.destroy();
      hlsRef.current = null;
    }

    const cleanUrl = streamUrl.trim();
    // Enrutar streams externos a través de /api/proxy para cumplir con el CSP estricto de Discord Activity
    const playbackUrl =
      cleanUrl.startsWith('http') && !cleanUrl.includes('/api/proxy')
        ? `/api/proxy?url=${encodeURIComponent(cleanUrl)}`
        : cleanUrl;

    setIsBuffering(true);
    const bufferTimer = setTimeout(() => setIsBuffering(false), 3000);

    if (cleanUrl.includes('.m3u8') && Hls.isSupported()) {
      const hls = new Hls({
        enableWorker: true,
        lowLatencyMode: true,
        backBufferLength: 90,
      });
      hls.loadSource(playbackUrl);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, () => {
        clearTimeout(bufferTimer);
        setIsBuffering(false);
        video
          .play()
          .then(() => {
            setIsPlaying(true);
          })
          .catch(() => {
            video.muted = true;
            setIsMuted(true);
            video
              .play()
              .then(() => {
                setIsPlaying(true);
              })
              .catch(() => {
                setIsPlaying(false);
              });
          });
      });
      hls.on(Hls.Events.ERROR, (event, data) => {
        if (data.fatal) {
          switch (data.type) {
            case Hls.ErrorTypes.NETWORK_ERROR:
              hls.startLoad();
              break;
            case Hls.ErrorTypes.MEDIA_ERROR:
              hls.recoverMediaError();
              break;
            default:
              hls.destroy();
              break;
          }
        }
        setIsBuffering(false);
      });
      hlsRef.current = hls;
    } else if (
      cleanUrl.includes('.m3u8') &&
      video.canPlayType('application/vnd.apple.mpegurl')
    ) {
      video.src = playbackUrl;
      video.load();
      video
        .play()
        .then(() => {
          setIsPlaying(true);
          setIsBuffering(false);
        })
        .catch(() => {
          setIsBuffering(false);
        });
    } else {
      video.src = playbackUrl;
      video.load();
      video
        .play()
        .then(() => {
          setIsPlaying(true);
          setIsBuffering(false);
          showToast(`Cargado: ${activeMediaTitle || 'Stream'}`, 'success');
        })
        .catch(() => {
          setIsBuffering(false);
        });
    }

    return () => {
      clearTimeout(bufferTimer);
      if (hlsRef.current) {
        hlsRef.current.destroy();
        hlsRef.current = null;
      }
    };
  }, [streamUrl, isWebEmbed, youtubeId, twitchChannel]);

  // Fullscreen Event Listener
  useEffect(() => {
    const handleFsChange = () => {
      if (!document.fullscreenElement) {
        setIsFullscreen(false);
      }
    };
    document.addEventListener('fullscreenchange', handleFsChange);
    document.addEventListener('webkitfullscreenchange', handleFsChange);
    return () => {
      document.removeEventListener('fullscreenchange', handleFsChange);
      document.removeEventListener('webkitfullscreenchange', handleFsChange);
    };
  }, []);

  // Hybrid Smart Fullscreen Handler (Supports Native and CSS Full-Window inside Discord Iframes)
  const toggleFullscreen = () => {
    const container = document.getElementById('video-viewport-box');
    if (!container) return;

    const isCurrentlyFull = isFullscreen || !!document.fullscreenElement;

    if (isCurrentlyFull) {
      if (document.fullscreenElement) {
        document.exitFullscreen().catch(() => {});
      }
      setIsFullscreen(false);
      triggerOSD('solar:quit-full-screen-bold', 'Ventana Normal');
    } else {
      setIsFullscreen(true);
      const cAny = container as any;
      const requestMethod =
        container.requestFullscreen ||
        cAny.webkitRequestFullscreen ||
        cAny.mozRequestFullScreen ||
        cAny.msRequestFullscreen;
      if (requestMethod) {
        requestMethod.call(container).catch(() => {
          // Handled smoothly by CSS is-fullscreen-mode
        });
      }
      triggerOSD('solar:full-screen-bold', 'Pantalla Completa');
    }
  };

  // Speed Selector
  const cyclePlaybackSpeed = () => {
    const speeds = [0.75, 1, 1.25, 1.5, 2];
    const nextIdx = (speeds.indexOf(playbackSpeed) + 1) % speeds.length;
    const newSpeed = speeds[nextIdx];
    setPlaybackSpeed(newSpeed);
    if (videoRef.current) {
      videoRef.current.playbackRate = newSpeed;
    }
    triggerOSD('solar:speedometer-bold-duotone', `${newSpeed}x`);
    showToast(`Velocidad: ${newSpeed}x`, 'info');
  };

  const formatTime = (secs) => {
    if (isNaN(secs) || secs < 0) return '00:00';
    const h = Math.floor(secs / 3600);
    const m = Math.floor((secs % 3600) / 60);
    const s = Math.floor(secs % 60);
    if (h > 0) {
      return `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
    }
    return `${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`;
  };

  // Keyboard Shortcuts Engine
  useEffect(() => {
    const handleKeyDown = (e) => {
      if (['INPUT', 'TEXTAREA'].includes(document.activeElement.tagName))
        return;

      switch (e.key.toLowerCase()) {
        case ' ':
        case 'k':
          e.preventDefault();
          togglePlay();
          break;
        case 'f':
          e.preventDefault();
          toggleFullscreen();
          break;
        case 'm':
          e.preventDefault();
          toggleMute();
          break;
        case 'p':
          e.preventDefault();
          togglePiP();
          break;
        case 't':
          e.preventDefault();
          setIsCinemaMode((prev) => !prev);
          triggerOSD(
            isCinemaMode
              ? 'solar:sun-2-bold-duotone'
              : 'solar:moon-bold-duotone',
            isCinemaMode ? 'Modo Normal' : 'Modo Teatro',
          );
          break;
        case 'arrowleft':
          e.preventDefault();
          seekDelta(-10);
          break;
        case 'arrowright':
          e.preventDefault();
          seekDelta(10);
          break;
        case 'arrowup':
          e.preventDefault();
          adjustVolume(0.05);
          break;
        case 'arrowdown':
          e.preventDefault();
          adjustVolume(-0.05);
          break;
        case '?':
          setShowShortcutsModal((prev) => !prev);
          break;
        default:
          break;
      }
    };

    window.addEventListener('keydown', handleKeyDown);
    return () => window.removeEventListener('keydown', handleKeyDown);
  }, [isPlaying, volume, isMuted, isCinemaMode, duration, currentTime]);

  return (
    <div className={`app-root ${isCinemaMode ? 'cinema-lights-off' : ''}`}>
      {/* Toast Notification Container */}
      <div className="toast-container">
        {toasts.map((t) => (
          <div key={t.id} className={`toast-card toast-${t.type}`}>
            <span className="toast-dot"></span>
            <span>{t.message}</span>
          </div>
        ))}
      </div>

      {/* 1. Header Bar */}
      <header className="app-header">
        <div className="brand-badge">
          <div className="brand-icon-wrap eye-brand-wrap">
            <img
              src="/orion-eye.png"
              alt="Orion Eye"
              className="brand-eye-img"
            />
          </div>
          <div>
            <div className="brand-title">
              ORION<span>XN</span> ANIME & CINEMA
            </div>
            <div className="brand-tag">Discord Embedded App SDK</div>
          </div>
        </div>

        <div className="header-actions">
          <div
            className="sync-health-pill"
            title="Sincronización en tiempo real"
          >
            <span className="pulse-dot"></span>
            <span>
              {channelId
                ? `#${channelId.substring(0, 8)} • En Vivo`
                : 'Sincronizado'}
            </span>
          </div>

          <button
            className="btn-icon-subtle"
            onClick={toggleFullscreen}
            title="Pantalla Completa (F)"
          >
            <Icon
              icon={
                isFullscreen
                  ? 'solar:quit-full-screen-bold'
                  : 'solar:full-screen-bold'
              }
              width="18"
              height="18"
            />
            <span>{isFullscreen ? 'Salir' : 'Pantalla Completa'}</span>
          </button>

          <button
            className="btn-icon-subtle"
            onClick={() => setShowShortcutsModal(true)}
            title="Atajos de Teclado (?)"
          >
            <Icon icon="solar:keyboard-bold-duotone" width="18" height="18" />
            <span>Atajos</span>
          </button>
        </div>
      </header>

      {/* 2. Full Theater View */}
      <main className="main-content full-theater-layout">
        <div className="video-theater-wrapper">
          <div className="ambient-backlight-container">
            <div
              className={`ambient-glow ${isPlaying || youtubeId || twitchChannel ? 'active' : ''}`}
            ></div>

            <div
              className={`video-viewport ${isFullscreen ? 'is-fullscreen-mode' : ''} ${showMobileControls ? 'controls-visible' : 'controls-hidden'}`}
              id="video-viewport-box"
              onClick={handleViewportTouchOrClick}
            >
              {/* Floating Quick Action Bar (Top of Player) */}
              {streamUrl && (
                <div
                  className={`floating-top-bar ${showMobileControls ? 'mobile-show' : ''}`}
                >
                  <div className="top-media-title">
                    <Icon
                      icon="solar:clapperboard-play-bold-duotone"
                      width="16"
                      height="16"
                    />
                    <span>{activeMediaTitle || 'Reproducción en Vivo'}</span>
                  </div>
                  <div className="top-action-buttons">
                    {!youtubeId && !twitchChannel && (
                      <button
                        className="quick-btn"
                        onClick={togglePiP}
                        title="Picture in Picture (P)"
                      >
                        <Icon
                          icon="solar:pip-2-bold-duotone"
                          width="18"
                          height="18"
                        />
                      </button>
                    )}
                    <button
                      className="quick-btn"
                      onClick={() => setIsCinemaMode(!isCinemaMode)}
                      title="Modo Teatro (T)"
                    >
                      <Icon
                        icon={
                          isCinemaMode
                            ? 'solar:sun-2-bold-duotone'
                            : 'solar:moon-bold-duotone'
                        }
                        width="18"
                        height="18"
                      />
                    </button>
                    <button
                      className="quick-btn"
                      onClick={toggleFullscreen}
                      title={
                        isFullscreen
                          ? 'Salir de Pantalla Completa (F)'
                          : 'Pantalla Completa (F)'
                      }
                    >
                      <Icon
                        icon={
                          isFullscreen
                            ? 'solar:quit-full-screen-bold'
                            : 'solar:full-screen-bold'
                        }
                        width="18"
                        height="18"
                      />
                    </button>
                    <button
                      className="quick-btn btn-danger-close"
                      onClick={closeStream}
                      title="Cerrar Reproducción"
                    >
                      <Icon
                        icon="solar:close-circle-bold-duotone"
                        width="18"
                        height="18"
                      />
                    </button>
                  </div>
                </div>
              )}

              {/* YouTube Player */}
              {youtubeId ? (
                <iframe
                  src={`https://www.youtube.com/embed/${youtubeId}?autoplay=1&playsinline=1`}
                  title={activeMediaTitle || 'YouTube Video'}
                  className="embedded-media-iframe"
                  allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
                  allowFullScreen
                />
              ) : twitchChannel ? (
                /* Twitch Player */
                <iframe
                  src={`https://player.twitch.tv/?channel=${twitchChannel}&parent=${window.location.hostname}&autoplay=true`}
                  title={activeMediaTitle || 'Twitch Stream'}
                  className="embedded-media-iframe"
                  allowFullScreen
                />
              ) : isWebEmbed ? (
                /* Web Embed Anime Player (Playmudos, JKAnime, Streamwish, etc.) */
                <iframe
                  src={streamUrl}
                  title={activeMediaTitle || 'Reproductor de Anime'}
                  className="embedded-media-iframe"
                  allow="accelerometer; autoplay; clipboard-write; encrypted-media; gyroscope; picture-in-picture; web-share"
                  allowFullScreen
                  onLoad={() => setIsBuffering(false)}
                />
              ) : (
                /* HTML5 / HLS Native Video Player */
                <video
                  ref={videoRef}
                  onTimeUpdate={() => {
                    if (videoRef.current) {
                      setCurrentTime(videoRef.current.currentTime);
                      setDuration(videoRef.current.duration || 0);
                    }
                  }}
                  onWaiting={() => setIsBuffering(true)}
                  onPlaying={() => setIsBuffering(false)}
                  onEnded={() => setIsPlaying(false)}
                  onError={() => setIsBuffering(false)}
                  playsInline
                  crossOrigin="anonymous"
                  preload="auto"
                  onClick={togglePlay}
                />
              )}

              {/* Center Big Play Button (If Video Loaded but Paused) */}
              {streamUrl &&
                !isPlaying &&
                !isBuffering &&
                !youtubeId &&
                !twitchChannel &&
                !isWebEmbed && (
                  <div className="center-play-overlay" onClick={togglePlay}>
                    <div className="big-play-circle">
                      <Icon icon="solar:play-bold" width="36" height="36" />
                    </div>
                    <span className="big-play-label">
                      Haz clic para reproducir
                    </span>
                  </div>
                )}

              {/* On-Screen Display (OSD) HUD */}
              {osdMessage && (
                <div className="osd-hud-badge">
                  <Icon
                    icon={osdMessage.icon}
                    width="22"
                    height="22"
                    className="osd-icon-svg"
                  />
                  <span className="osd-text">{osdMessage.text}</span>
                </div>
              )}

              {/* Buffering Spinner */}
              {isBuffering && (
                <div className="buffering-overlay">
                  <div className="spinner"></div>
                  <span>Sincronizando anime HD...</span>
                </div>
              )}

              {/* Empty State Screen (Clean, Focused on Video) */}
              {!streamUrl && (
                <div className="empty-state-card">
                  <div className="hero-icon-wrap">
                    <Icon
                      icon="solar:clapperboard-play-bold-duotone"
                      width="56"
                      height="56"
                      className="hero-solar-icon"
                    />
                  </div>
                  <h2 className="hero-title">Sala de Anime & Streaming</h2>
                  <p className="hero-desc">
                    Busca tu anime favorito abajo o pega un enlace para verlo
                    sincronizado con todos en la llamada.
                  </p>
                  <div className="empty-state-hints">
                    <div className="hint-tag">
                      <Icon
                        icon="solar:play-circle-bold-duotone"
                        width="14"
                        height="14"
                      />
                      <span>Catálogo de Anime en Emisión</span>
                    </div>
                    <div className="hint-tag">
                      <Icon
                        icon="solar:full-screen-bold"
                        width="14"
                        height="14"
                      />
                      <span>Pantalla Completa & PiP</span>
                    </div>
                    <div className="hint-tag">
                      <Icon
                        icon="solar:refresh-circle-bold-duotone"
                        width="14"
                        height="14"
                      />
                      <span>Sincronización Automática</span>
                    </div>
                  </div>
                </div>
              )}

              {/* Custom Video Controls Bar (Only for native video) */}
              {streamUrl && !youtubeId && !twitchChannel && !isWebEmbed && (
                <div
                  className={`custom-controls-overlay ${showMobileControls ? 'mobile-show' : ''}`}
                >
                  <div
                    ref={progressTrackRef}
                    className={`progress-track-wrapper ${isScrubbing ? 'is-scrubbing' : ''}`}
                    onMouseDown={handleScrubStart}
                    onMouseMove={handleProgressMouseMove}
                    onMouseLeave={handleProgressMouseLeave}
                    onTouchStart={handleTouchStart}
                    onTouchMove={handleTouchScrub}
                    onTouchEnd={handleTouchEnd}
                  >
                    {/* Hover Timestamp Tooltip (like YouTube) */}
                    {hoverTime !== null && (
                      <div
                        className="scrub-tooltip"
                        style={{ left: `${hoverPos}%` }}
                      >
                        {formatTime(hoverTime)}
                      </div>
                    )}

                    {/* Ghost Hover Preview Bar */}
                    {hoverTime !== null && (
                      <div
                        className="progress-hover-ghost"
                        style={{ width: `${hoverPos}%` }}
                      />
                    )}

                    {/* Active Progress Fill */}
                    <div
                      className="progress-fill"
                      style={{
                        width: `${duration ? (currentTime / duration) * 100 : 0}%`,
                      }}
                    >
                      <div className="progress-thumb"></div>
                    </div>
                  </div>

                  <div className="controls-row">
                    <div className="left-controls">
                      <button
                        className="ctrl-btn"
                        onClick={togglePlay}
                        title="Play/Pausa (Espacio)"
                      >
                        <Icon
                          icon={
                            isPlaying ? 'solar:pause-bold' : 'solar:play-bold'
                          }
                          width="20"
                          height="20"
                        />
                      </button>

                      <button
                        className="ctrl-btn"
                        onClick={() => seekDelta(-10)}
                        title="Retroceder 10s (←)"
                      >
                        <Icon
                          icon="solar:replay-10-seconds-bold"
                          width="20"
                          height="20"
                        />
                      </button>

                      <button
                        className="ctrl-btn"
                        onClick={() => seekDelta(10)}
                        title="Adelantar 10s (→)"
                      >
                        <Icon
                          icon="solar:forward-10-seconds-bold"
                          width="20"
                          height="20"
                        />
                      </button>

                      <div className="volume-slider-wrap">
                        <button
                          className="ctrl-btn"
                          onClick={toggleMute}
                          title="Silenciar (M)"
                        >
                          <Icon
                            icon={
                              isMuted || volume === 0
                                ? 'solar:volume-cross-bold-duotone'
                                : volume < 0.5
                                  ? 'solar:volume-small-bold-duotone'
                                  : 'solar:volume-loud-bold-duotone'
                            }
                            width="20"
                            height="20"
                          />
                        </button>
                        <input
                          type="range"
                          min="0"
                          max="1"
                          step="0.05"
                          value={isMuted ? 0 : volume}
                          onChange={(e) => {
                            const val = parseFloat(e.target.value);
                            setVolume(val);
                            if (videoRef.current) {
                              videoRef.current.volume = val;
                              videoRef.current.muted = val === 0;
                              setIsMuted(val === 0);
                            }
                          }}
                        />
                      </div>

                      <span className="time-display">
                        {formatTime(currentTime)} / {formatTime(duration)}
                      </span>
                    </div>

                    <div className="right-controls">
                      <div
                        className={`audio-equalizer-wrap ${isPlaying ? 'active' : ''}`}
                        title="Audio Spectrum en Vivo"
                      >
                        <span className="eq-bar"></span>
                        <span className="eq-bar"></span>
                        <span className="eq-bar"></span>
                        <span className="eq-bar"></span>
                      </div>

                      <button
                        className="ctrl-btn speed-btn"
                        onClick={cyclePlaybackSpeed}
                        title="Velocidad de Reproducción"
                      >
                        <Icon
                          icon="solar:speedometer-bold-duotone"
                          width="16"
                          height="16"
                          style={{ marginRight: '3px' }}
                        />
                        {playbackSpeed}x
                      </button>

                      <button
                        className="ctrl-btn"
                        onClick={togglePiP}
                        title="Picture in Picture (P)"
                      >
                        <Icon
                          icon="solar:pip-2-bold-duotone"
                          width="20"
                          height="20"
                        />
                      </button>

                      <button
                        className="ctrl-btn"
                        onClick={() => setIsCinemaMode(!isCinemaMode)}
                        title="Modo Teatro (T)"
                      >
                        <Icon
                          icon={
                            isCinemaMode
                              ? 'solar:sun-2-bold-duotone'
                              : 'solar:moon-bold-duotone'
                          }
                          width="20"
                          height="20"
                        />
                      </button>

                      <button
                        className="ctrl-btn"
                        onClick={toggleFullscreen}
                        title={
                          isFullscreen
                            ? 'Salir de Pantalla Completa (F)'
                            : 'Pantalla Completa (F)'
                        }
                      >
                        <Icon
                          icon={
                            isFullscreen
                              ? 'solar:quit-full-screen-bold'
                              : 'solar:full-screen-bold'
                          }
                          width="20"
                          height="20"
                        />
                      </button>
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* Control Deck (Search & Universal URL Input) */}
          <div className="glass-panel control-deck-panel">
            <div className="deck-header-row">
              <div className="deck-title">
                <Icon
                  icon="solar:magnifer-bold-duotone"
                  width="20"
                  height="20"
                  className="deck-solar-icon"
                />
                <span>Explorador de Anime & Streaming HD</span>
                <span className="hint-pill">Catálogo Directo</span>
              </div>
            </div>

            <form onSubmit={handleSearch} className="search-form-group">
              <div className="search-input-wrap">
                <Icon
                  icon="solar:magnifer-bold-duotone"
                  width="18"
                  height="18"
                  className="search-inline-icon"
                />
                <input
                  type="text"
                  placeholder="Busca un anime (ej. Solo Leveling, Jujutsu Kaisen, Demon Slayer, Naruto)..."
                  value={searchQuery}
                  onChange={(e) => setSearchQuery(e.target.value)}
                  className="search-input"
                />
              </div>
              <button
                type="submit"
                className="btn-glow-primary"
                disabled={isSearching}
              >
                <Icon
                  icon="solar:magnifer-bold-duotone"
                  width="16"
                  height="16"
                />
                <span>{isSearching ? 'Buscando...' : 'Buscar Anime'}</span>
              </button>
            </form>

            {/* Universal URL Input */}
            <div className="input-glow-group" style={{ marginTop: '0.75rem' }}>
              <div className="search-input-wrap" style={{ flex: 1 }}>
                <Icon
                  icon="solar:link-circle-bold-duotone"
                  width="18"
                  height="18"
                  className="search-inline-icon"
                />
                <input
                  type="text"
                  placeholder="O pega un enlace web (YouTube, Twitch, enlace de video .mp4/.m3u8)..."
                  value={streamUrl}
                  onChange={(e) => setStreamUrl(e.target.value)}
                  onKeyDown={(e) => e.key === 'Enter' && loadStream(streamUrl)}
                  className="search-input"
                />
              </div>
              <button
                className="btn-glow-secondary"
                onClick={() => loadStream(streamUrl)}
              >
                <Icon
                  icon="solar:play-circle-bold-duotone"
                  width="18"
                  height="18"
                />
                <span>Cargar Enlace</span>
              </button>
            </div>

            {/* Selected Anime Episode Selector Drawer */}
            {selectedAnime && (
              <div className="episode-selector-drawer">
                <div className="selected-anime-header">
                  <div className="selected-anime-title">
                    <Icon
                      icon="solar:clapperboard-play-bold-duotone"
                      width="18"
                      height="18"
                      style={{ color: 'var(--accent-cyan)' }}
                    />
                    <span>{selectedAnime.title}</span>
                    <span className="season-badge-pill">
                      {selectedAnime.seasonLabel || 'Temporada 1'} (
                      {selectedAnime.year})
                    </span>
                    <span className="hint-pill">
                      {selectedAnime.episodes
                        ? `${selectedAnime.episodes} Episodios`
                        : 'En emisión'}
                    </span>
                  </div>
                  <button
                    className="btn-icon-subtle"
                    onClick={() => setSelectedAnime(null)}
                  >
                    <Icon
                      icon="solar:close-circle-bold-duotone"
                      width="16"
                      height="16"
                    />
                    <span>Cerrar</span>
                  </button>
                </div>

                {/* Multi-Season Quick Switcher */}
                {searchResults.filter((a) =>
                  a.title
                    .toLowerCase()
                    .includes(selectedAnime.title.split(' ')[0].toLowerCase()),
                ).length > 1 && (
                  <div className="drawer-seasons-row">
                    <span className="drawer-seasons-label">
                      <Icon
                        icon="solar:layers-bold-duotone"
                        width="14"
                        height="14"
                      />
                      Cambiar Temporada:
                    </span>
                    <div className="drawer-seasons-pills">
                      {searchResults
                        .filter((a) =>
                          a.title
                            .toLowerCase()
                            .includes(
                              selectedAnime.title.split(' ')[0].toLowerCase(),
                            ),
                        )
                        .map((relAnime) => (
                          <button
                            key={relAnime.id}
                            className={`btn-season-switch ${relAnime.id === selectedAnime.id ? 'active' : ''}`}
                            onClick={() => setSelectedAnime(relAnime)}
                          >
                            {relAnime.seasonLabel} ({relAnime.year})
                          </button>
                        ))}
                    </div>
                  </div>
                )}

                <div className="episode-buttons-grid">
                  {Array.from(
                    { length: Math.min(selectedAnime.episodes || 12, 24) },
                    (_, i) => i + 1,
                  ).map((ep) => (
                    <button
                      key={ep}
                      className="btn-ep-pill"
                      disabled={isLoadingEpisode}
                      onClick={() => playAnimeEpisode(selectedAnime, ep)}
                    >
                      <Icon icon="solar:play-bold" width="12" height="12" />
                      <span>Ep. {ep}</span>
                    </button>
                  ))}
                </div>
              </div>
            )}

            {/* Search Results Grid with Season Filter Chips */}
            {searchResults.length > 0 && !selectedAnime && (
              <div className="search-results-tray">
                <div className="tray-header-row">
                  <div className="tray-title">
                    <Icon
                      icon="solar:clapperboard-play-bold-duotone"
                      width="16"
                      height="16"
                    />
                    <span>Resultados ({searchResults.length}):</span>
                  </div>

                  {/* Season Filter Bar */}
                  <div className="season-filter-bar">
                    <button
                      className={`filter-chip ${seasonFilter === 'ALL' ? 'active' : ''}`}
                      onClick={() => setSeasonFilter('ALL')}
                    >
                      <span>Todas</span>
                    </button>
                    {searchResults.some((a) => a.seasonNumber === 1) && (
                      <button
                        className={`filter-chip ${seasonFilter === '1' ? 'active' : ''}`}
                        onClick={() => setSeasonFilter('1')}
                      >
                        <span>Temporada 1</span>
                      </button>
                    )}
                    {searchResults.some((a) => a.seasonNumber === 2) && (
                      <button
                        className={`filter-chip ${seasonFilter === '2' ? 'active' : ''}`}
                        onClick={() => setSeasonFilter('2')}
                      >
                        <span>Temporada 2</span>
                      </button>
                    )}
                    {searchResults.some((a) => a.seasonNumber >= 3) && (
                      <button
                        className={`filter-chip ${seasonFilter === '3' ? 'active' : ''}`}
                        onClick={() => setSeasonFilter('3')}
                      >
                        <span>Temporada 3+</span>
                      </button>
                    )}
                    {searchResults.some(
                      (a) => a.format === 'MOVIE' || a.seasonNumber === 0,
                    ) && (
                      <button
                        className={`filter-chip ${seasonFilter === 'MOVIE' ? 'active' : ''}`}
                        onClick={() => setSeasonFilter('MOVIE')}
                      >
                        <span>Películas</span>
                      </button>
                    )}
                  </div>
                </div>

                <div className="results-grid">
                  {searchResults
                    .filter((anime) => {
                      if (seasonFilter === 'ALL') return true;
                      if (seasonFilter === '1') return anime.seasonNumber === 1;
                      if (seasonFilter === '2') return anime.seasonNumber === 2;
                      if (seasonFilter === '3') return anime.seasonNumber >= 3;
                      if (seasonFilter === 'MOVIE')
                        return (
                          anime.format === 'MOVIE' || anime.seasonNumber === 0
                        );
                      return true;
                    })
                    .map((anime) => (
                      <div
                        key={anime.id}
                        className="anime-search-card"
                        onClick={() => setSelectedAnime(anime)}
                      >
                        <img
                          src={anime.image}
                          alt={anime.title}
                          className="anime-poster"
                        />
                        <div className="anime-card-info">
                          <div className="anime-card-title">{anime.title}</div>
                          <div className="season-badge-pill">
                            {anime.seasonLabel} • {anime.year}
                          </div>
                          <div className="anime-card-meta">
                            <Icon
                              icon="solar:star-bold-duotone"
                              width="12"
                              height="12"
                              style={{ color: '#ebcb8b' }}
                            />
                            <span>
                              {anime.score} • {anime.episodes || '?'} eps
                            </span>
                          </div>
                          <div className="anime-card-genres">
                            {anime.genres.map((g, i) => (
                              <span key={i} className="genre-pill">
                                {g}
                              </span>
                            ))}
                          </div>
                          <button
                            className="btn-play-ep"
                            onClick={(e) => {
                              e.stopPropagation();
                              setSelectedAnime(anime);
                            }}
                          >
                            <Icon
                              icon="solar:play-circle-bold-duotone"
                              width="14"
                              height="14"
                            />
                            <span>Ver Episodios</span>
                          </button>
                        </div>
                      </div>
                    ))}
                </div>
              </div>
            )}
          </div>
        </div>
      </main>

      {/* 3. Keyboard Shortcuts Modal */}
      {showShortcutsModal && (
        <div
          className="modal-backdrop"
          onClick={() => setShowShortcutsModal(false)}
        >
          <div
            className="modal-dialog glass-panel"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="modal-header">
              <div
                style={{ display: 'flex', alignItems: 'center', gap: '8px' }}
              >
                <Icon
                  icon="solar:keyboard-bold-duotone"
                  width="22"
                  height="22"
                  className="modal-solar-icon"
                />
                <h3>Atajos de Teclado</h3>
              </div>
              <button
                className="btn-close"
                onClick={() => setShowShortcutsModal(false)}
              >
                <Icon
                  icon="solar:close-circle-bold-duotone"
                  width="20"
                  height="20"
                />
              </button>
            </div>
            <div className="modal-body shortcuts-list">
              <div className="shortcut-row">
                <kbd>Espacio</kbd> o <kbd>K</kbd>{' '}
                <span>Play / Pausar video</span>
              </div>
              <div className="shortcut-row">
                <kbd>F</kbd> <span>Pantalla completa</span>
              </div>
              <div className="shortcut-row">
                <kbd>P</kbd> <span>Picture-in-Picture (Ventana flotante)</span>
              </div>
              <div className="shortcut-row">
                <kbd>M</kbd> <span>Silenciar / Desmutear audio</span>
              </div>
              <div className="shortcut-row">
                <kbd>T</kbd> <span>Modo Teatro / Luces</span>
              </div>
              <div className="shortcut-row">
                <kbd>←</kbd> / <kbd>→</kbd>{' '}
                <span>Retroceder / Adelantar 10 segundos</span>
              </div>
              <div className="shortcut-row">
                <kbd>↑</kbd> / <kbd>↓</kbd>{' '}
                <span>Subir / Bajar volumen (+5% / -5%)</span>
              </div>
              <div className="shortcut-row">
                <kbd>?</kbd> <span>Mostrar esta ayuda</span>
              </div>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
