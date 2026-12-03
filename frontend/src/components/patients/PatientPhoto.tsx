import { useEffect, useRef, useState } from 'react';
import { Camera, FileImage } from 'lucide-react';
import { registrationApi } from '../../api';

export function PatientPhoto({ patientId, photo, onPhoto }: {
  patientId?: string; photo: File | null; onPhoto: (file: File | null) => void;
}) {
  const video = useRef<HTMLVideoElement>(null);
  const stream = useRef<MediaStream | null>(null);
  const mounted = useRef(true);
  const [preview, setPreview] = useState('');
  const [existing, setExisting] = useState('');
  const [camera, setCamera] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    mounted.current = true;
    let current = true;
    if (patientId) void registrationApi.photo(patientId).then(url => { if (current) setExisting(url); }).catch(() => {});
    return () => {
      mounted.current = false;
      current = false;
      stream.current?.getTracks().forEach(track => track.stop());
    };
  }, [patientId]);

  useEffect(() => {
    if (!photo) { setPreview(''); return; }
    const reader = new FileReader();
    reader.onload = () => setPreview(String(reader.result));
    reader.readAsDataURL(photo);
    return () => { if (reader.readyState === FileReader.LOADING) reader.abort(); };
  }, [photo]);

  function select(file?: File) {
    if (!file) return;
    if (!['image/jpeg', 'image/png'].includes(file.type) || file.size > 2 * 1024 * 1024) {
      setError('Choose a JPG or PNG up to 2 MB.');
      return;
    }
    setError('');
    onPhoto(file);
  }
  function stop() {
    stream.current?.getTracks().forEach(track => track.stop());
    stream.current = null;
    setCamera(false);
  }
  async function start() {
    setError('');
    try {
      const media = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user', width: { ideal: 720 } }, audio: false });
      if (!mounted.current || !video.current) { media.getTracks().forEach(track => track.stop()); return; }
      stream.current?.getTracks().forEach(track => track.stop());
      stream.current = media;
      video.current.srcObject = media;
      setCamera(true);
    } catch { setError('Camera unavailable. Check permissions or upload a photo.'); }
  }
  function capture() {
    if (!video.current?.videoWidth) return;
    const canvas = document.createElement('canvas');
    canvas.width = video.current.videoWidth;
    canvas.height = video.current.videoHeight;
    canvas.getContext('2d')?.drawImage(video.current, 0, 0);
    canvas.toBlob(blob => { if (blob && mounted.current) select(new File([blob], 'portrait.jpg', { type: 'image/jpeg' })); }, 'image/jpeg', .86);
    stop();
  }
  return <div className="space-y-4">
    <div><h2 className="font-semibold">Patient photo</h2>
      <p className="mt-1 text-sm text-slate-600">Optional. Use the camera with the patient’s permission or choose a JPG or PNG up to 2 MB.</p></div>
    <div className="flex flex-wrap items-center gap-4">
      <div className="grid h-28 w-28 shrink-0 place-items-center overflow-hidden rounded-full bg-slate-100 text-slate-500">
        {preview || existing ? <img src={preview || existing} alt="Patient photo preview" className="h-full w-full object-cover" /> : <FileImage aria-hidden className="h-7 w-7" />}
      </div>
      <div className="space-y-2">
        <label htmlFor="patient-photo" className="block text-sm font-medium">Upload JPG or PNG</label>
        <input id="patient-photo" type="file" accept="image/jpeg,image/png" className="clinical-field max-w-full text-sm" onChange={e => select(e.target.files?.[0])} />
        {photo && <button type="button" className="clinical-button" onClick={() => onPhoto(null)}>Remove selected photo</button>}
      </div>
    </div>
    <video ref={video} autoPlay muted playsInline hidden={!camera} className="max-h-64 max-w-full rounded-xl bg-slate-900" aria-label="Live camera preview" />
    <div className="flex flex-wrap gap-2">{camera ? <>
      <button type="button" className="clinical-primary" onClick={capture}>Capture photo</button>
      <button type="button" className="clinical-button" onClick={stop}>Stop camera</button>
    </> : <button type="button" className="clinical-button" onClick={() => void start()}><Camera aria-hidden className="h-4 w-4" /> Open camera</button>}</div>
    {error && <p role="alert" className="text-sm text-rose-700">{error}</p>}
  </div>;
}
