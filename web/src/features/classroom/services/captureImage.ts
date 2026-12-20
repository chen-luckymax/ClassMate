/** Screen-capture frame loading, cropping and pixel-rect helpers.

Coordinates are kept in the frame's natural pixels (not CSS pixels): the crop
canvas draws from those dimensions, so display scaling, DPR and window zoom do
not shift the selected region.

The actual full-screen grab happens on the local server (``/vision/screenshot``
uses Pillow ``ImageGrab``); the browser never opens a ``getDisplayMedia`` picker.
 */

export interface SelectionRect {
  x: number;
  y: number;
  w: number;
  h: number;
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

/** Read a ``data:image/...;base64,...`` URL (server screenshot) into a canvas. */
export function dataUrlToCanvas(dataUrl: string): Promise<HTMLCanvasElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    image.onload = () => {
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
    image.onerror = () => reject(new Error("截屏图片读取失败，请改用上传截图"));
    image.src = dataUrl;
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
