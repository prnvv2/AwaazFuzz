// A play button with a real waveform. Only one clip plays at a time.
import {h, toast} from "./kit.js";

const PLAY = "M5 3v14l12-7z", PAUSE = "M4 3h4v14H4zM12 3h4v14h-4z";
let playing = null, context = null;

function icon(path) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 20 20");
  svg.setAttribute("aria-hidden", "true");
  const shape = document.createElementNS("http://www.w3.org/2000/svg", "path");
  shape.setAttribute("d", path);
  svg.append(shape);
  return svg;
}

async function peaks(source, bars) {
  context ??= new OfflineAudioContext(1, 1, 16000);
  const data = await (await fetch(source)).arrayBuffer();
  const samples = (await context.decodeAudioData(data)).getChannelData(0);
  const size = Math.max(1, Math.floor(samples.length / bars));
  const heights = Array.from({length: bars}, (_, i) => {
    let top = 0;
    for (let j = i * size; j < (i + 1) * size; j += 4) top = Math.max(top, Math.abs(samples[j] ?? 0));
    return top;
  });
  const most = Math.max(...heights, 0.01);
  return heights.map(height => height / most);
}

export function player(source, {dark = false, label = "Play the attack"} = {}) {
  if (!source) return h("p", {className: "hint"}, "The recording isn't kept in saved history.");
  const audio = new Audio(source);
  audio.preload = "none";
  const canvas = h("canvas", {"aria-hidden": "true"});
  const button = h("button", {type: "button", className: "main", ariaLabel: label}, icon(PLAY));
  let heights = Array(90).fill(0.12), frame = 0;

  function draw() {
    const ratio = devicePixelRatio || 1, {clientWidth: width, clientHeight: height} = canvas;
    if (!width) return;
    canvas.width = width * ratio;
    canvas.height = height * ratio;
    const pen = canvas.getContext("2d");
    pen.scale(ratio, ratio);
    const step = width / heights.length;
    const heard = audio.duration ? audio.currentTime / audio.duration : 0;
    heights.forEach((size, i) => {
      const tall = Math.max(3, size * height);
      pen.fillStyle = i / heights.length < heard ? (dark ? "#f2a20c" : "#c97f00") : (dark ? "#7f9c8f" : "#8fa398");
      pen.beginPath();
      pen.roundRect(i * step, (height - tall) / 2, Math.max(1.5, step - 2), tall, 2);
      pen.fill();
    });
  }
  function tick() {
    draw();
    if (!audio.paused) frame = requestAnimationFrame(tick);
  }
  audio.addEventListener("play", () => {
    if (playing && playing !== audio) playing.pause();
    playing = audio;
    button.replaceChildren(icon(PAUSE));
    button.ariaLabel = "Pause";
    tick();
  });
  audio.addEventListener("pause", () => {
    cancelAnimationFrame(frame);
    button.replaceChildren(icon(PLAY));
    button.ariaLabel = label;
    draw();
  });
  const toggle = () => audio.paused
    ? audio.play().catch(() => toast("The browser blocked the sound. Press play again."))
    : audio.pause();
  button.addEventListener("click", toggle);
  canvas.addEventListener("click", event => {
    if (audio.duration) audio.currentTime = event.offsetX / canvas.clientWidth * audio.duration;
    if (audio.paused) toggle(); else draw();
  });
  new ResizeObserver(draw).observe(canvas);
  // Decoding waits until the waveform is on screen.
  new IntersectionObserver((seen, watcher) => {
    if (!seen.some(entry => entry.isIntersecting)) return;
    watcher.disconnect();
    peaks(source, 90).then(found => { heights = found; draw(); }, () => {});
  }).observe(canvas);
  const box = h("div", {className: "wave"}, button, canvas);
  box.start = toggle;
  return box;
}

export const quiet = () => playing?.pause();
