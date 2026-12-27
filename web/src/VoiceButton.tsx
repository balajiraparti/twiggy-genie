import { useEffect, useRef, useState } from "react";
import { transcribeApi } from "./api";
import "./voice.css";

// Voice typing that works in any browser with a microphone: the browser records and our
// server writes it down with open-source Whisper. It only fills the input box. Nothing is
// sent to Genie until the user presses Send, so a misheard dish or "yes" can't order.

const LONGEST_MS = 30_000;
// Safari records MP4; the others record WebM or Ogg.
const FORMATS = ["audio/webm", "audio/mp4", "audio/ogg"];

const MIC_PROBLEMS: Record<string, string> = {
  NotAllowedError:
    "The microphone is blocked. Allow it for this site in your browser settings, then try again.",
  NotFoundError: "I couldn't find a microphone. Check that one is connected.",
  NotReadableError:
    "The microphone is busy or switched off. Close other apps using it, then try again.",
};
const PROBLEMS: Record<string, string> = {
  TRANSCRIPTION_UNAVAILABLE:
    "I couldn't turn that into text just now. Please try again or type it.",
  UNAUTHORIZED: "Your session has ended. Please sign in again.",
};
const FAILED =
  "Voice typing stopped unexpectedly. Please try again or type your request.";

type Take = { recorder?: MediaRecorder; upload: AbortController };

export function VoiceButton({
  token,
  text,
  onText,
  onNotice,
  disabled,
}: {
  token: string;
  text: string;
  onText: (next: string) => void;
  onNotice: (message: string) => void;
  disabled: boolean;
}) {
  const [state, setState] = useState<"idle" | "listening" | "writing">("idle");
  const button = useRef<HTMLButtonElement>(null);
  // The recording in progress. A take that is no longer here has been cancelled.
  const active = useRef<Take | null>(null);

  function release(take: Take) {
    take.upload.abort();
    if (take.recorder?.state === "recording") take.recorder.stop();
    take.recorder?.stream.getTracks().forEach((t) => t.stop());
  }

  function cancel() {
    const take = active.current;
    if (!take) return;
    active.current = null;
    release(take);
    // Redraw after the typing event is done. Redrawing inside it would undo the keystroke.
    setTimeout(() => {
      if (active.current) return;
      setState("idle");
      onNotice("");
    });
  }

  // Typing takes over from voice. Only the user fires "input" events.
  useEffect(() => {
    const form = button.current?.form;
    form?.addEventListener("input", cancel);
    return () => form?.removeEventListener("input", cancel);
  });

  // So does sending a request, including from a suggestion.
  useEffect(() => {
    if (disabled) cancel();
  }, [disabled]);

  // Leaving the chat must release the microphone.
  useEffect(
    () => () => {
      const take = active.current;
      active.current = null;
      if (take) release(take);
    },
    [],
  );

  function finish(take: Take, message: string) {
    if (active.current !== take) return;
    active.current = null;
    release(take);
    setState("idle");
    onNotice(message);
  }

  async function start() {
    if (!navigator.mediaDevices?.getUserMedia || !window.MediaRecorder) {
      onNotice(
        "This page can't use the microphone. Open it over HTTPS or localhost in an up-to-date browser.",
      );
      return;
    }
    const before = text.trim();
    const take: Take = { upload: new AbortController() };
    active.current = take;
    setState("listening");
    onNotice("Allow the microphone if your browser asks.");
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      // Cancelled while the browser was asking.
      if (active.current !== take) {
        stream.getTracks().forEach((t) => t.stop());
        return;
      }
      const recorder = new MediaRecorder(stream, {
        mimeType: FORMATS.find((f) => MediaRecorder.isTypeSupported(f)),
        audioBitsPerSecond: 32_000,
      });
      take.recorder = recorder;
      const chunks: Blob[] = [];
      recorder.ondataavailable = (e) => chunks.push(e.data);
      const limit = setTimeout(
        () => recorder.state === "recording" && recorder.stop(),
        LONGEST_MS,
      );
      recorder.onstop = async () => {
        clearTimeout(limit);
        stream.getTracks().forEach((t) => t.stop());
        if (active.current !== take) return;
        setState("writing");
        onNotice("Writing down what you said…");
        try {
          const audio = new Blob(chunks, { type: recorder.mimeType });
          const heard = await transcribeApi(token, audio, take.upload.signal);
          if (active.current !== take) return;
          if (!heard) {
            finish(take, "I didn't hear anything. Press the microphone again.");
            return;
          }
          onText([before, heard].filter(Boolean).join(" "));
          finish(take, "Check the words, then press Send.");
        } catch (err) {
          const { code } = err as { code?: string };
          finish(take, PROBLEMS[code || ""] || FAILED);
        }
      };
      recorder.start();
      onNotice("Listening… press the microphone again when you've finished.");
    } catch (err) {
      finish(take, MIC_PROBLEMS[(err as Error).name] || FAILED);
    }
  }

  function toggle() {
    const recorder = active.current?.recorder;
    if (recorder?.state === "recording") recorder.stop();
    else if (active.current) cancel();
    else start();
  }

  const label = state === "listening" ? "Stop listening" : "Speak your request";
  return (
    <button
      ref={button}
      type="button"
      className={state === "idle" ? "voice" : `voice ${state}`}
      aria-label={label}
      aria-pressed={state === "listening"}
      title={label}
      disabled={disabled || state === "writing"}
      onClick={toggle}
    >
      {/* A microphone between two sound waves. */}
      <svg viewBox="0 0 24 24" width="24" height="24" aria-hidden="true">
        <rect x="9" y="3" width="6" height="11" rx="3" />
        <path d="M6.5 11.5a5.5 5.5 0 0 0 11 0M12 17v4M9 21h6" />
        <path className="wave" d="M3.5 7.5v5M20.5 7.5v5" />
      </svg>
    </button>
  );
}
