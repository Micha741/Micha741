// Vlastní hlas Piper v telefonu (sherpa-onnx). V Expo Go, na webu a ve starší verzi aplikace modul není → null.
import { NativeModule, requireOptionalNativeModule } from 'expo';

declare class PiperTtsModule extends NativeModule<{}> {
  /** knihovna sherpa-onnx se načetla (telefon ARM) */
  isAvailable(): boolean;
  /** připíše na konec .onnx údaje pro sherpa-onnx (base64 z onnxMetadataBytes) */
  prepareVoice(onnxPath: string, metaBase64: string): Promise<boolean>;
  /** načte hlas (model .onnx a tokens.txt); vrátí vzorkovací frekvenci */
  load(modelPath: string, tokensPath: string): Promise<number>;
  /** přečte text (rychlost 0,5–2), next = další věta se připraví předem; true = dočteno, false = zastaveno */
  speak(text: string, speed: number, next?: string | null): Promise<boolean>;
  stop(): void;
  unload(): void;
}

export default requireOptionalNativeModule<PiperTtsModule>('PiperTts');
