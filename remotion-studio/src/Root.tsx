import React from "react";
import { Composition } from "remotion";
import { ExplainerVideo, defaultProps } from "./ExplainerVideo";

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="Explainer16x9"
        component={ExplainerVideo}
        durationInFrames={30 * 15}
        fps={30}
        width={1920}
        height={1080}
        defaultProps={defaultProps}
      />
      <Composition
        id="Explainer9x16"
        component={ExplainerVideo}
        durationInFrames={30 * 15}
        fps={30}
        width={1080}
        height={1920}
        defaultProps={defaultProps}
      />
    </>
  );
};
