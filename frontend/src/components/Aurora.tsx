import { useEffect, useRef, type CSSProperties } from "react";
import "./Aurora.css";

type AuroraProps = {
  colorStops?: string[];
  amplitude?: number;
  speed?: number;
  paused?: boolean;
  className?: string;
  style?: CSSProperties;
};

const MAX_STOPS = 5;

const VERTEX_SHADER = `#version 300 es
in vec2 aPosition;
void main() {
  gl_Position = vec4(aPosition, 0.0, 1.0);
}`;

const FRAGMENT_SHADER = `#version 300 es
precision highp float;
uniform vec2 uResolution;
uniform float uTime;
uniform float uAmplitude;
uniform float uOpacity;
uniform int uStopCount;
uniform vec3 uStops[${MAX_STOPS}];
out vec4 outColor;

vec3 colorAt(float position) {
  float scaled = clamp(position, 0.0, 1.0) * float(uStopCount - 1);
  int index = min(int(floor(scaled)), uStopCount - 2);
  float blend = smoothstep(0.0, 1.0, fract(scaled));
  return mix(uStops[index], uStops[index + 1], blend);
}

void main() {
  vec2 uv = gl_FragCoord.xy / uResolution;
  float y = 1.0 - uv.y;
  float phase = uTime * 0.42;
  float wave =
    sin(uv.x * 10.0 + phase) * 0.034 +
    sin(uv.x * 21.0 - phase * 0.73) * 0.018 +
    sin(uv.x * 4.0 + phase * 0.38) * 0.026;
  float edge = 0.14 + wave * uAmplitude;
  float body = 1.0 - smoothstep(edge - 0.035, edge + 0.19, y);
  float crest = exp(-abs(y - edge) * 17.0);
  float shimmer = 0.94 + 0.06 * sin(uv.x * 31.0 - phase * 1.3);
  vec3 color = colorAt(uv.x + sin(phase * 0.35) * 0.025);
  color = mix(color, vec3(1.0), crest * 0.18);
  float alpha = clamp((body * 0.92 + crest * 0.12) * shimmer * uOpacity, 0.0, 1.0);
  outColor = vec4(color * alpha, alpha);
}`;

function compileShader(
  gl: WebGL2RenderingContext,
  type: number,
  source: string,
): WebGLShader | null {
  const shader = gl.createShader(type);
  if (!shader) return null;
  gl.shaderSource(shader, source);
  gl.compileShader(shader);
  if (gl.getShaderParameter(shader, gl.COMPILE_STATUS)) return shader;
  gl.deleteShader(shader);
  return null;
}

function createAuroraProgram(gl: WebGL2RenderingContext): WebGLProgram | null {
  const vertex = compileShader(gl, gl.VERTEX_SHADER, VERTEX_SHADER);
  const fragment = compileShader(gl, gl.FRAGMENT_SHADER, FRAGMENT_SHADER);
  const program = gl.createProgram();
  if (!vertex || !fragment || !program) {
    if (vertex) gl.deleteShader(vertex);
    if (fragment) gl.deleteShader(fragment);
    if (program) gl.deleteProgram(program);
    return null;
  }
  gl.attachShader(program, vertex);
  gl.attachShader(program, fragment);
  gl.bindAttribLocation(program, 0, "aPosition");
  gl.linkProgram(program);
  gl.deleteShader(vertex);
  gl.deleteShader(fragment);
  if (gl.getProgramParameter(program, gl.LINK_STATUS)) return program;
  gl.deleteProgram(program);
  return null;
}

function parseColor(value: string): [number, number, number] {
  const hex = value.replace(/^#/, "");
  const expanded = hex.length === 3
    ? hex.split("").map((character) => `${character}${character}`).join("")
    : hex;
  if (!/^[\da-f]{6}$/i.test(expanded)) return [1, 1, 1];
  return [
    parseInt(expanded.slice(0, 2), 16) / 255,
    parseInt(expanded.slice(2, 4), 16) / 255,
    parseInt(expanded.slice(4, 6), 16) / 255,
  ];
}

export default function Aurora({
  colorStops = ["#4338ff", "#0878e8", "#00d6a0", "#48ed70", "#4338ff"],
  amplitude = 1,
  speed = 1,
  paused = false,
  className = "",
  style,
}: AuroraProps) {
  const containerRef = useRef<HTMLDivElement>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const settingsRef = useRef({ colorStops, amplitude, speed, paused });
  const wakeRef = useRef<(() => void) | null>(null);
  settingsRef.current = { colorStops, amplitude, speed, paused };

  useEffect(() => {
    const container = containerRef.current;
    const canvas = canvasRef.current;
    const gl = canvas?.getContext("webgl2", {
      alpha: true,
      premultipliedAlpha: true,
      antialias: false,
      depth: false,
      stencil: false,
    });
    if (!container || !canvas || !gl) return undefined;

    const program = createAuroraProgram(gl);
    if (!program) return undefined;
    const buffer = gl.createBuffer();
    const vertexArray = gl.createVertexArray();
    if (!buffer || !vertexArray) {
      gl.deleteProgram(program);
      if (buffer) gl.deleteBuffer(buffer);
      if (vertexArray) gl.deleteVertexArray(vertexArray);
      return undefined;
    }

    gl.bindVertexArray(vertexArray);
    gl.bindBuffer(gl.ARRAY_BUFFER, buffer);
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 3, -1, -1, 3]),
      gl.STATIC_DRAW,
    );
    gl.enableVertexAttribArray(0);
    gl.vertexAttribPointer(0, 2, gl.FLOAT, false, 0, 0);

    const resolution = gl.getUniformLocation(program, "uResolution");
    const time = gl.getUniformLocation(program, "uTime");
    const amplitudeUniform = gl.getUniformLocation(program, "uAmplitude");
    const opacity = gl.getUniformLocation(program, "uOpacity");
    const stopCount = gl.getUniformLocation(program, "uStopCount");
    const stops = gl.getUniformLocation(program, "uStops[0]");
    const palette = new Float32Array(MAX_STOPS * 3);
    const motionPreference = window.matchMedia("(prefers-reduced-motion: reduce)");
    let reducedMotion = motionPreference.matches;
    let visible = true;
    let raf = 0;
    let lastFrame = 0;
    let elapsed = 0;

    const draw = () => {
      const current = settingsRef.current;
      const colors = current.colorStops.slice(0, MAX_STOPS);
      while (colors.length < 2) colors.push(colors[0] ?? "#4338ff");
      const normalized = colors.length > MAX_STOPS ? colors.slice(0, MAX_STOPS) : colors;
      palette.fill(0);
      normalized.forEach((color, index) => {
        palette.set(parseColor(color), index * 3);
      });

      gl.viewport(0, 0, canvas.width, canvas.height);
      gl.useProgram(program);
      gl.bindVertexArray(vertexArray);
      if (resolution) gl.uniform2f(resolution, canvas.width, canvas.height);
      if (time) gl.uniform1f(time, elapsed);
      if (amplitudeUniform) gl.uniform1f(amplitudeUniform, Math.max(0, current.amplitude));
      if (opacity) gl.uniform1f(opacity, 0.96);
      if (stopCount) gl.uniform1i(stopCount, normalized.length);
      if (stops) gl.uniform3fv(stops, palette);
      gl.drawArrays(gl.TRIANGLES, 0, 3);
    };

    const frame = (now: number) => {
      raf = 0;
      if (!visible || document.hidden) return;
      if (settingsRef.current.paused || reducedMotion) {
        draw();
        lastFrame = 0;
        return;
      }
      const delta = lastFrame
        ? Math.min((now - lastFrame) / 1000, 0.05)
        : 1 / 60;
      lastFrame = now;
      elapsed += delta * Math.max(0, settingsRef.current.speed);
      draw();
      raf = window.requestAnimationFrame(frame);
    };

    const wake = () => {
      if (!raf && visible && !document.hidden) {
        raf = window.requestAnimationFrame(frame);
      }
    };

    const resize = () => {
      const rect = container.getBoundingClientRect();
      const pixelRatio = Math.min(window.devicePixelRatio || 1, 1.25);
      const pixelBudgetRatio = Math.sqrt(600_000 / Math.max(1, rect.width * rect.height));
      const ratio = Math.min(pixelRatio, pixelBudgetRatio);
      canvas.width = Math.max(1, Math.round(rect.width * ratio));
      canvas.height = Math.max(1, Math.round(rect.height * ratio));
      draw();
      wake();
    };

    const handleVisibility = () => {
      lastFrame = 0;
      wake();
    };
    const handleMotionPreference = (event: MediaQueryListEvent) => {
      reducedMotion = event.matches;
      lastFrame = 0;
      wake();
    };
    const resizeObserver = new ResizeObserver(resize);
    const intersectionObserver = new IntersectionObserver((entries) => {
      visible = entries.some((entry) => entry.isIntersecting);
      if (visible) {
        lastFrame = 0;
        wake();
      } else if (raf) {
        window.cancelAnimationFrame(raf);
        raf = 0;
      }
    });

    resizeObserver.observe(container);
    intersectionObserver.observe(container);
    document.addEventListener("visibilitychange", handleVisibility);
    motionPreference.addEventListener("change", handleMotionPreference);
    container.dataset.webgl = "true";
    resize();
    wakeRef.current = wake;

    return () => {
      window.cancelAnimationFrame(raf);
      wakeRef.current = null;
      resizeObserver.disconnect();
      intersectionObserver.disconnect();
      document.removeEventListener("visibilitychange", handleVisibility);
      motionPreference.removeEventListener("change", handleMotionPreference);
      delete container.dataset.webgl;
      gl.deleteProgram(program);
      gl.deleteBuffer(buffer);
      gl.deleteVertexArray(vertexArray);
    };
  }, []);

  useEffect(() => {
    wakeRef.current?.();
  });

  return (
    <div
      ref={containerRef}
      className={`pagetrail-aurora${className ? ` ${className}` : ""}`}
      style={{
        "--aurora-one": colorStops[0],
        "--aurora-two": colorStops[1] ?? colorStops[0],
        "--aurora-three": colorStops[2] ?? colorStops[1] ?? colorStops[0],
        "--aurora-four": colorStops[3] ?? colorStops[2] ?? colorStops[0],
        "--aurora-five": colorStops[4] ?? colorStops[0],
        ...style,
      } as CSSProperties}
      aria-hidden="true"
    >
      <canvas ref={canvasRef} className="pagetrail-aurora__canvas" />
      <span className="pagetrail-aurora__ribbon pagetrail-aurora__ribbon--one" />
      <span className="pagetrail-aurora__ribbon pagetrail-aurora__ribbon--two" />
      <span className="pagetrail-aurora__glow" />
    </div>
  );
}
