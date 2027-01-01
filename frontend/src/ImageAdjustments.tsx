import { useT } from './i18n';
import { Button } from './ui';

interface Props {
  brightness: number;
  contrast: number;
  onBrightness: (v: number) => void;
  onContrast: (v: number) => void;
  photo?: number;
  onPhoto?: (v: number) => void;
}

/** Общие настройки яркости, контраста и прозрачности снимка для всех редакторов и просмотра карты. */
export function ImageAdjustments({ brightness, contrast, onBrightness, onContrast, photo, onPhoto }: Props) {
  const t = useT();
  const changed = brightness !== 100 || contrast !== 100 || (photo !== undefined && photo !== 100);
  return <>
    {photo !== undefined && onPhoto && (
      <label className="field">
        <span className="field-label">{t('result.photo')}: {photo}%</span>
        <input type="range" min={0} max={100} value={photo} onChange={(e) => onPhoto(Number(e.target.value))} />
      </label>
    )}
    <label className="field">
      <span className="field-label">{t('gray.brightness')}: {brightness}%</span>
      <input type="range" min={50} max={200} value={brightness} onChange={(e) => onBrightness(Number(e.target.value))} />
    </label>
    <label className="field">
      <span className="field-label">{t('gray.contrast')}: {contrast}%</span>
      <input type="range" min={50} max={200} value={contrast} onChange={(e) => onContrast(Number(e.target.value))} />
    </label>
    {changed && <Button small kind="quiet" onClick={() => { onBrightness(100); onContrast(100); onPhoto?.(100); }}>{t('gray.resetView')}</Button>}
  </>;
}
