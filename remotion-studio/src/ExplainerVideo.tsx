import React from "react";
import {
  AbsoluteFill,
  Audio,
  Img,
  OffthreadVideo,
  Sequence,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

export type Beat = {
  startSec: number;
  durationSec: number;
  tag: string;
  heading: string;
  layout: "stat" | "highlight" | "chart" | "timeline";
  bgMedia?: string; // URL or public/ path to MP4 B-roll or PNG/JPG image
  stat?: { number: number; prefix?: string; suffix?: string; subtitle: string };
  quote?: string;
  bars?: { label: string; value: number; color: string; note: string }[];
  steps?: { title: string; detail: string }[];
};

export type CaptionChunk = { startSec: number; endSec: number; text: string };

export type ExplainerProps = {
  channelName: string;
  audioSrc?: string;
  beats: Beat[];
  captions: CaptionChunk[];
};

export const defaultProps: ExplainerProps = {
  channelName: "The One Techie",
  beats: [
    {
      startSec: 0,
      durationSec: 5,
      tag: "UK PARLIAMENT • DIVISION 126",
      heading: "New Clause 62 Defeated",
      layout: "stat",
      stat: { number: 368, suffix: " NOES", subtitle: "vs. 44 Ayes on 17 November 2026" },
    },
    {
      startSec: 5,
      durationSec: 5,
      tag: "OFFICIAL RECORD HIGHLIGHT",
      heading: "What Happens Before Rules Change",
      layout: "highlight",
      quote:
        "A defeated backbench clause does not activate 10-year ILR overnight. Legal changes require a formal Statement of Changes.",
    },
    {
      startSec: 10,
      durationSec: 5,
      tag: "NEXT STAGES",
      heading: "3 Milestones to Watch",
      layout: "timeline",
      steps: [
        { title: "1. House of Lords", detail: "Peers can press for targeted transitional protection" },
        { title: "2. Statement of Changes", detail: "Home Office lays official Immigration Rules" },
        { title: "3. Commencement Date", detail: "Determines which Skilled Worker cohorts are protected" },
      ],
    },
  ],
  captions: [
    { startSec: 0, endSec: 2.5, text: "Before you assume your 5-year ILR protection is gone," },
    { startSec: 2.5, endSec: 5, text: "check what the House of Lords decides next." },
  ],
};

const BeatScene: React.FC<{ beat: Beat }> = ({ beat }) => {
  const frame = useCurrentFrame();
  const { fps, width, height } = useVideoConfig();
  const isVert = height > width;

  const enter = spring({ frame, fps, config: { damping: 16, stiffness: 120 } });
  const scaleBg = interpolate(frame, [0, beat.durationSec * fps], [1.02, 1.1], {
    extrapolateRight: "clamp",
  });

  const isVideo = beat.bgMedia?.toLowerCase().endsWith(".mp4");

  return (
    <AbsoluteFill style={{ backgroundColor: "#090E1C", overflow: "hidden" }}>
      {beat.bgMedia ? (
        <AbsoluteFill style={{ transform: `scale(${scaleBg})`, opacity: 0.42 }}>
          {isVideo ? (
            <OffthreadVideo src={beat.bgMedia} style={{ width: "100%", height: "100%", objectFit: "cover" }} muted />
          ) : (
            <Img src={beat.bgMedia} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
          )}
        </AbsoluteFill>
      ) : (
        <AbsoluteFill
          style={{
            background: "radial-gradient(circle at 25% 20%, #1E3A8A 0%, #090E1C 68%)",
          }}
        />
      )}

      {/* Glass card with spring entrance */}
      <div
        style={{
          margin: isVert ? "180px 56px 320px" : "105px 110px 185px",
          padding: isVert ? "44px" : "56px 64px",
          borderRadius: 28,
          backgroundColor: "rgba(15, 23, 42, 0.84)",
          border: "2px solid rgba(56, 189, 248, 0.35)",
          boxShadow: "0 24px 60px rgba(0,0,0,0.55)",
          transform: `translateY(${(1 - enter) * 40}px) scale(${0.96 + 0.04 * enter})`,
          opacity: enter,
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          fontFamily: "Segoe UI, Inter, sans-serif",
          color: "#F8FAFC",
        }}
      >
        <div style={{ color: "#FBBF24", fontSize: 24, fontWeight: 800, letterSpacing: 2, marginBottom: 14 }}>
          {beat.tag}
        </div>
        <div style={{ fontSize: isVert ? 48 : 56, fontWeight: 800, lineHeight: 1.15, marginBottom: 36 }}>
          {beat.heading}
        </div>

        {beat.layout === "stat" && beat.stat && (
          <div>
            <div style={{ fontSize: isVert ? 108 : 136, fontWeight: 900, color: "#38BDF8", lineHeight: 1 }}>
              {beat.stat.prefix ?? ""}
              {Math.round(beat.stat.number * enter).toLocaleString()}
              {beat.stat.suffix ?? ""}
            </div>
            <div
              style={{
                height: 8,
                width: `${Math.round(enter * 100)}%`,
                background: "linear-gradient(90deg, #38BDF8, #FBBF24)",
                borderRadius: 6,
                margin: "24px 0",
              }}
            />
            <div style={{ fontSize: 32, color: "#CBD5E1" }}>{beat.stat.subtitle}</div>
          </div>
        )}

        {beat.layout === "highlight" && beat.quote && (
          <div
            style={{
              backgroundColor: "#F8FAFC",
              color: "#0F172A",
              padding: "36px 40px",
              borderRadius: 20,
              fontSize: 34,
              fontWeight: 700,
              lineHeight: 1.45,
              borderLeft: "10px solid #FBBF24",
            }}
          >
            <span
              style={{
                background: `linear-gradient(90deg, rgba(253,224,71,0.85) ${Math.round(
                  interpolate(frame, [8, 45], [0, 100], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })
                )}%, transparent 0%)`,
                padding: "4px 6px",
                borderRadius: 6,
              }}
            >
              {beat.quote}
            </span>
          </div>
        )}

        {beat.layout === "chart" && beat.bars && (
          <div style={{ display: "flex", flexDirection: "column", gap: 22 }}>
            {beat.bars.map((b, i) => {
              const maxVal = Math.max(...beat.bars!.map((x) => x.value), 1);
              const barProg = spring({ frame: Math.max(0, frame - i * 5), fps, config: { damping: 18 } });
              return (
                <div key={i} style={{ display: "flex", alignItems: "center", gap: 20 }}>
                  <div style={{ width: 220, fontSize: 26, fontWeight: 700 }}>{b.label}</div>
                  <div style={{ flex: 1, height: 42, background: "rgba(30,41,59,0.9)", borderRadius: 10, overflow: "hidden" }}>
                    <div
                      style={{
                        width: `${(b.value / maxVal) * 100 * barProg}%`,
                        height: "100%",
                        backgroundColor: b.color,
                        borderRadius: 10,
                      }}
                    />
                  </div>
                  <div style={{ width: 240, fontSize: 22, color: "#94A3B8" }}>{b.note}</div>
                </div>
              );
            })}
          </div>
        )}

        {beat.layout === "timeline" && beat.steps && (
          <div style={{ display: "flex", flexDirection: "column", gap: 26 }}>
            {beat.steps.map((s, i) => {
              const stepProg = spring({ frame: Math.max(0, frame - i * 14), fps, config: { damping: 16 } });
              return (
                <div
                  key={i}
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: 22,
                    opacity: stepProg,
                    transform: `translateX(${(1 - stepProg) * 32}px)`,
                  }}
                >
                  <div
                    style={{
                      width: 24,
                      height: 24,
                      borderRadius: 12,
                      marginTop: 8,
                      backgroundColor: "#FBBF24",
                      flexShrink: 0,
                    }}
                  />
                  <div>
                    <div style={{ fontSize: 30, fontWeight: 700 }}>{s.title}</div>
                    <div style={{ fontSize: 24, color: "#94A3B8", marginTop: 4 }}>{s.detail}</div>
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>
    </AbsoluteFill>
  );
};

export const ExplainerVideo: React.FC<ExplainerProps> = ({ channelName, audioSrc, beats, captions }) => {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const t = frame / fps;

  const activeCap = captions.find((c) => t >= c.startSec && t <= c.endSec);
  const showPromo = (t >= 2.0 && t <= 8.5) || t >= durationInFrames / fps - 10;

  return (
    <AbsoluteFill style={{ backgroundColor: "#090E1C" }}>
      {audioSrc ? <Audio src={audioSrc} /> : null}

      {beats.map((b, idx) => (
        <Sequence key={idx} from={Math.round(b.startSec * fps)} durationInFrames={Math.max(1, Math.round(b.durationSec * fps))}>
          <BeatScene beat={b} />
        </Sequence>
      ))}

      {/* Top-right channel badge */}
      <div
        style={{
          position: "absolute",
          top: 26,
          right: 36,
          padding: "10px 22px",
          borderRadius: 999,
          backgroundColor: "rgba(10, 15, 28, 0.85)",
          border: "2px solid rgba(56, 189, 248, 0.7)",
          color: "#F8FAFC",
          fontFamily: "Segoe UI, Inter, sans-serif",
          fontWeight: 800,
          fontSize: 20,
          letterSpacing: 1,
        }}
      >
        ● {channelName.toUpperCase()}
      </div>

      {/* Subscribe promo pill */}
      {showPromo && (
        <div
          style={{
            position: "absolute",
            top: 22,
            left: 110,
            display: "flex",
            alignItems: "center",
            gap: 18,
            padding: "8px 10px 8px 24px",
            borderRadius: 999,
            backgroundColor: "rgba(15, 23, 42, 0.92)",
            border: "2px solid #FBBF24",
            color: "#F8FAFC",
            fontFamily: "Segoe UI, Inter, sans-serif",
            fontWeight: 700,
            fontSize: 22,
          }}
        >
          <span>{channelName} • Weekly Plain-English Breakdowns</span>
          <span
            style={{
              backgroundColor: "#DC2626",
              padding: "8px 18px",
              borderRadius: 999,
              fontSize: 18,
              fontWeight: 800,
            }}
          >
            SUBSCRIBE
          </span>
        </div>
      )}

      {/* Dynamic synced caption pill */}
      {activeCap && (
        <div
          style={{
            position: "absolute",
            bottom: 42,
            left: 0,
            right: 0,
            display: "flex",
            justifyContent: "center",
          }}
        >
          <div
            style={{
              backgroundColor: "rgba(10, 15, 28, 0.92)",
              border: "2px solid #38BDF8",
              borderRadius: 18,
              padding: "14px 32px",
              color: "#F8FAFC",
              fontFamily: "Segoe UI, Inter, sans-serif",
              fontSize: 36,
              fontWeight: 800,
              maxWidth: "82%",
              textAlign: "center",
            }}
          >
            {activeCap.text}
          </div>
        </div>
      )}

      {/* Progress bar */}
      <div style={{ position: "absolute", bottom: 0, left: 0, right: 0, height: 8, background: "#1E293B" }}>
        <div style={{ height: "100%", width: `${(frame / durationInFrames) * 100}%`, background: "#38BDF8" }} />
      </div>
    </AbsoluteFill>
  );
};
