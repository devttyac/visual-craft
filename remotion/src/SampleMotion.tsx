import React from 'react';
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from 'remotion';

export const SampleMotion: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const barProgress = spring({
    frame,
    fps,
    config: { damping: 18, stiffness: 90, mass: 0.9 },
  });
  const opacity = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: 'clamp' });
  const barWidth = Math.round(140 + barProgress * 760);

  return (
    <AbsoluteFill
      style={{
        backgroundColor: '#f6f3ec',
        color: '#17171a',
        fontFamily: 'system-ui, -apple-system, sans-serif',
        justifyContent: 'center',
        padding: '96px',
      }}
    >
      <div
        style={{
          fontSize: 22,
          letterSpacing: '0.14em',
          textTransform: 'uppercase',
          opacity: opacity * 0.72,
        }}
      >
        Visual Craft Starter
      </div>
      <div
        style={{
          fontSize: 64,
          fontWeight: 700,
          marginTop: 18,
          lineHeight: 1.08,
          opacity,
        }}
      >
        Deterministic Motion Pipeline
      </div>
      <div
        style={{
          marginTop: 40,
          height: 16,
          width: barWidth,
          backgroundColor: '#0e6251',
          borderRadius: 4,
        }}
      />
    </AbsoluteFill>
  );
};
