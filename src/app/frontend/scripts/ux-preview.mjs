import { Buffer } from 'node:buffer';

export async function selectPreview(encode, maxBytes = 16 * 1024) {
  let preview;
  for (const width of [320, 256, 192, 128]) {
    preview = await encode(width);
    if (preview.length <= maxBytes) break;
  }
  return preview;
}

export async function createPreview(page, fullBytes) {
  return selectPreview(async (width) => Buffer.from(await page.evaluate(async ({ source, width }) => {
    const image = new globalThis.Image();
    image.src = `data:image/png;base64,${source}`;
    await image.decode();
    const canvas = globalThis.document.createElement('canvas');
    canvas.width = width;
    canvas.height = Math.max(1, Math.round(image.naturalHeight * width / image.naturalWidth));
    const drawing = canvas.getContext('2d');
    drawing.drawImage(image, 0, 0, canvas.width, canvas.height);
    const pixels = drawing.getImageData(0, 0, canvas.width, canvas.height);
    for (let i = 0; i < pixels.data.length; i += 4) {
      for (let channel = 0; channel < 3; channel++) {
        pixels.data[i + channel] = Math.round(pixels.data[i + channel] / 17) * 17;
      }
    }
    drawing.putImageData(pixels, 0, 0);
    return canvas.toDataURL('image/png').split(',')[1];
  }, { source: fullBytes.toString('base64'), width }), 'base64'));
}
