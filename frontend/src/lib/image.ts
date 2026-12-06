/** Shrinks a form photo in the browser before upload. Phone cameras produce
 *  3–5 MB, 4000 px images; agents upload over patchy mobile data, and Claude
 *  only ever reads 1568 px on the long edge anyway. 2000 px matches the
 *  server's PDF rendering (backend/app/services/pdf.py MAX_STORED_DIMENSION),
 *  so every stored form is the same size and still easy for a reviewer to read.
 *
 *  Never makes things worse: PDFs, small images, formats the browser can't
 *  decode (e.g. HEIC outside Safari) and results that come out bigger all
 *  fall back to the original file. */
export const MAX_UPLOAD_DIMENSION = 2000;
const JPEG_QUALITY = 0.85;
/** Below this, a photo is already cheap to send — don't touch it. */
const SKIP_BELOW_BYTES = 400 * 1024;

export async function shrinkForUpload(file: File): Promise<File> {
  if (!file.type.startsWith("image/") || file.size < SKIP_BELOW_BYTES) return file;
  try {
    // createImageBitmap applies the photo's EXIF rotation, so a portrait
    // phone shot is stored upright rather than sideways.
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    const scale = Math.min(1, MAX_UPLOAD_DIMENSION / Math.max(bitmap.width, bitmap.height));
    const width = Math.round(bitmap.width * scale);
    const height = Math.round(bitmap.height * scale);

    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext("2d");
    if (!ctx) return file;
    ctx.fillStyle = "#fff"; // transparent PNG areas become white, not black
    ctx.fillRect(0, 0, width, height);
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(bitmap, 0, 0, width, height);
    bitmap.close();

    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, "image/jpeg", JPEG_QUALITY));
    if (!blob || blob.size >= file.size) return file;
    const name = file.name.replace(/\.[^.]+$/, "") + ".jpg";
    return new File([blob], name, { type: "image/jpeg", lastModified: file.lastModified });
  } catch {
    return file;
  }
}
