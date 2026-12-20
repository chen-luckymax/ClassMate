/** Screen-capture frame grabbing, cropping and pixel-rect helpers.

Coordinates are kept in the frame's natural pixels (not CSS pixels): the crop
canvas draws from those dimensions, so display scaling, DPR and window zoom do
not shift the selected region.
 */

export interface SelectionRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

/** Grab one frame from a shared screen / tab / window via getDisplayMedia. */
export async function grabDisplayFrame(): Promise<HTMLCanvasElement> {
  if (!navigator.mediaDevices?.getDisplayMedia) {
    throw new Error("当前浏览器不支持屏幕抓取，请改用上传截图");
  }
  const stream = await navigator.mediaDevices.getDisplayMedia({ video: { frameRate: 1 }, audio: false });
  const track = stream.getVideoTracks()[0];
  try {
    const settings = track.getSettings();
    const width = settings.width ?? 1280;
    const height = settings.height ?? 720;
    const video = document.createElement("video");
    video.srcObject = stream;
    await video.play();
    await new Promise((resolve) => requestAnimationFrame(() => resolve(null)));
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) throw new Error("无法创建画面画布");
    ctx.drawImage(video, 0, 0, width, height);
    return canvas;
  } finally {
    track.stop();
    stream.getTracks().forEach((t) => t.stop());
  }
}

/** Read an uploaded image file into a canvas at its natural size. */
export function fileToCanvas(file: File): Promise<HTMLCanvasElement> {
  return new Promise((resolve, reject) => {
    const url = URL.createObjectURL(file);
    const image = new Image();
    image.onload = () => {
      URL.revokeObjectURL(url);
      const canvas = document.createElement("canvas");
      canvas.width = image.naturalWidth;
      canvas.height = image.naturalHeight;
      const ctx = canvas.getContext("2d");
      if (!ctx) {
        reject(new Error("无法创建画面画布"));
        return;
      }
      ctx.drawImage(image, 0, 0, canvas.width, canvas.height);
      resolve(canvas);
    };
    image.onerror = () => {
      URL.revokeObjectURL(url);
      reject(new Error("截图读取失败，请换一张图片"));
    };
    image.src = url;
  });
}

/** Crop the source canvas to the selection; a null selection keeps the whole frame. */
export function cropCanvas(source: HTMLCanvasElement, rect: SelectionRect | null): HTMLCanvasElement {
  const sx = Math.max(0, Math.floor(rect?.x ?? 0));
  const sy = Math.max(0, Math.floor(rect?.y ?? 0));
  const sw = Math.max(1, Math.floor(rect?.w ?? source.width - sx));
  const sh = Math.max(1, Math.floor(rect?.h ?? source.height - sy));
  const canvas = document.createElement("canvas");
  canvas.width = Math.min(sw, source.width - sx);
  canvas.height = Math.min(sh, source.height - sy);
  const ctx = canvas.getContext("2d");
  if (!ctx) throw new Error("无法创建裁剪画布");
  ctx.drawImage(source, sx, sy, canvas.width, canvas.height, 0, 0, canvas.width, canvas.height);
  return canvas;
}

/** Convert a CSS-pixel drag box on a displayed <img>/<canvas> to natural pixels. */
export function displayToNatural(
  rect: DOMRect,
  startX: number,
  startY: number,
  endX: number,
  endY: number,
  naturalWidth: number,
  naturalHeight: number,
): SelectionRect {
  const scaleX = naturalWidth / rect.width;
  const scaleY = naturalHeight / rect.height;
  const x0 = Math.min(startX, endX);
  const y0 = Math.min(startY, endY);
  const x1 = Math.max(startX, endX);
  const y1 = Math.max(startY, endY);
  return {
    x: Math.max(0, Math.floor((x0 - rect.left) * scaleX)),
    y: Math.max(0, Math.floor((y0 - rect.top) * scaleY)),
    w: Math.max(1, Math.floor((x1 - x0) * scaleX)),
    h: Math.max(1, Math.floor((y1 - y0) * scaleY)),
  };
}
