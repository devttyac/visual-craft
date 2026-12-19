import React from 'react';
import { Composition } from 'remotion';
import { SampleMotion } from './SampleMotion';

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="SampleMotion"
        component={SampleMotion}
        durationInFrames={72}
        fps={24}
        width={1280}
        height={720}
      />
    </>
  );
};
