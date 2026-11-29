import React, { useEffect, useRef } from 'react';

export default function AudioOrb({
  status,
  onClick,
  isVoicePlaying,
  isSensual,
}) {
  const canvasRef = useRef(null);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    let animationFrameId;

    const dpr = window.devicePixelRatio || 1;
    const size = 360;
    canvas.width = size * dpr;
    canvas.height = size * dpr;
    ctx.scale(dpr, dpr);

    const centerX = size / 2;
    const centerY = size / 2;

    // Stellar Particle System
    const particleCount = 54;
    const particles = [];
    for (let i = 0; i < particleCount; i++) {
      particles.push({
        angle: (i / particleCount) * Math.PI * 2,
        radiusOffset: Math.random() * 28,
        speed: 0.007 + Math.random() * 0.012,
        size: 1.2 + Math.random() * 2.2,
        alpha: 0.25 + Math.random() * 0.65,
        pulseSpeed: 0.02 + Math.random() * 0.03,
      });
    }

    let time = 0;

    const render = () => {
      time += 0.022;
      ctx.clearRect(0, 0, size, size);

      const isListening = status === 'listening';
      const isThinking = status === 'thinking';
      const isSpeaking = status === 'speaking' || isVoicePlaying;

      // Palette selection matching Orion Design System
      let primaryGlow = 'rgba(136, 192, 208, '; // Nord Cyan
      let coreColorA = '#ffffff';
      let coreColorB = '#88c0d0';
      let coreColorC = '#2e3440';
      let coreScale = 1.0 + Math.sin(time * 1.6) * 0.025;

      if (isListening) {
        // Red / Rose pulse when listening to user
        primaryGlow = 'rgba(224, 82, 82, ';
        coreColorB = '#e05252';
        coreColorC = '#3b1818';
        coreScale = 1.08 + Math.sin(time * 6.5) * 0.05;
      } else if (isThinking) {
        // Cyan / Blue fast processing
        primaryGlow = 'rgba(129, 161, 193, ';
        coreColorB = '#81a1c1';
        coreColorC = '#1c2838';
        coreScale = 0.96 + Math.sin(time * 8.0) * 0.04;
      } else if (isSpeaking) {
        if (isSensual) {
          // Sensual Magenta / Rose
          primaryGlow = 'rgba(232, 93, 158, ';
          coreColorB = '#e85d9e';
          coreColorC = '#380f25';
        } else {
          // Crystal Emerald / Cyan
          primaryGlow = 'rgba(136, 192, 208, ';
          coreColorC = '#142028';
        }
        coreScale = 1.12 + Math.sin(time * 8.5) * 0.08;
      }

      // 1. Celestial Atmospheric Outer Glow
      const outerGlow = ctx.createRadialGradient(
        centerX,
        centerY,
        35 * coreScale,
        centerX,
        centerY,
        155 * coreScale,
      );
      outerGlow.addColorStop(0, primaryGlow + '0.45)');
      outerGlow.addColorStop(0.5, primaryGlow + '0.12)');
      outerGlow.addColorStop(1, 'rgba(7, 7, 9, 0)');
      ctx.fillStyle = outerGlow;
      ctx.fillRect(0, 0, size, size);

      // 2. Dynamic Orbiting Particle Halo
      particles.forEach((p, idx) => {
        const speedMultiplier = isThinking
          ? 3.5
          : isSpeaking
            ? 2.2
            : isListening
              ? 1.6
              : 1.0;
        p.angle += p.speed * speedMultiplier;

        const currentDist =
          (75 + p.radiusOffset) * coreScale + Math.sin(time * 2.5 + idx) * 6;
        const px = centerX + Math.cos(p.angle) * currentDist;
        const py = centerY + Math.sin(p.angle) * currentDist;

        ctx.beginPath();
        ctx.arc(px, py, p.size, 0, Math.PI * 2);
        ctx.fillStyle = isListening
          ? `rgba(255, 130, 130, ${p.alpha})`
          : isSensual && isSpeaking
            ? `rgba(255, 150, 200, ${p.alpha})`
            : `rgba(216, 235, 245, ${p.alpha})`;
        ctx.shadowBlur = 8;
        ctx.shadowColor = primaryGlow + '0.8)';
        ctx.fill();
        ctx.shadowBlur = 0;
      });

      // 3. Central Glass Core with Refraction
      const coreRadius = 62 * coreScale;
      const coreGrad = ctx.createRadialGradient(
        centerX - coreRadius * 0.28,
        centerY - coreRadius * 0.28,
        coreRadius * 0.05,
        centerX,
        centerY,
        coreRadius,
      );
      coreGrad.addColorStop(0, coreColorA);
      coreGrad.addColorStop(0.35, coreColorB);
      coreGrad.addColorStop(0.85, coreColorC);
      coreGrad.addColorStop(1, '#070709');

      ctx.beginPath();
      ctx.arc(centerX, centerY, coreRadius, 0, Math.PI * 2);
      ctx.fillStyle = coreGrad;
      ctx.shadowBlur = 28;
      ctx.shadowColor = primaryGlow + '0.85)';
      ctx.fill();
      ctx.shadowBlur = 0;

      // 4. Subtle Horizon Ring
      ctx.beginPath();
      ctx.arc(centerX, centerY, coreRadius * 0.88, 0, Math.PI * 2);
      ctx.strokeStyle = 'rgba(255, 255, 255, 0.22)';
      ctx.lineWidth = 1.2;
      ctx.stroke();

      animationFrameId = requestAnimationFrame(render);
    };

    render();

    return () => {
      cancelAnimationFrame(animationFrameId);
    };
  }, [status, isVoicePlaying, isSensual]);

  return (
    <div
      className="orb-wrapper"
      onClick={onClick}
      role="button"
      tabIndex={0}
      aria-label="Orbe Interactivo de Voz"
    >
      <canvas ref={canvasRef} className="orb-canvas" />
    </div>
  );
}
