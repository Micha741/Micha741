package expo.modules.pipertts

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.util.Base64
import com.k2fsa.sherpa.onnx.OfflineTts
import com.k2fsa.sherpa.onnx.OfflineTtsConfig
import com.k2fsa.sherpa.onnx.OfflineTtsModelConfig
import com.k2fsa.sherpa.onnx.OfflineTtsVitsModelConfig
import expo.modules.kotlin.Promise
import expo.modules.kotlin.exception.CodedException
import expo.modules.kotlin.modules.Module
import expo.modules.kotlin.modules.ModuleDefinition
import java.io.File
import java.io.FileOutputStream
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.atomic.AtomicInteger

class PiperException(msg: String) : CodedException(msg)

/**
 * Čtení nahlas vlastním hlasem Piper (.onnx) přes sherpa-onnx – bez internetu.
 * Text se převádí po větách; další věta se připravuje, zatímco hraje aktuální (AudioTrack), takže čtení je plynulé.
 * Výslovnost (espeak-ng-data) je přibalená v aplikaci a při prvním použití se rozbalí do soukromé složky.
 */
class PiperTtsModule : Module() {
  private val worker = Executors.newSingleThreadExecutor()
  private var tts: OfflineTts? = null
  private var loadedKey = ""
  private var track: AudioTrack? = null
  private var trackRate = 0
  // každé speak() má číslo; stop() zvýší číslo a rozjeté čtení skončí
  private val generation = AtomicInteger(0)
  // převod textu na zvuk běží zvlášť, aby se další věta připravila během přehrávání
  private val generator = Executors.newSingleThreadExecutor()
  private val ahead = HashMap<String, Future<FloatArray>>()
  private var bufferFrames = 4096

  private fun synth(text: String, speed: Float, my: Int): FloatArray {
    val engine = tts ?: throw PiperException("Nejdřív vyberte vlastní hlas.")
    if (generation.get() != my) return FloatArray(0)
    return engine.generate(text = text, sid = 0, speed = speed).samples
  }

  private val context: Context
    get() = appContext.reactContext ?: throw PiperException("Aplikace není připravená.")

  private fun path(p: String): String = if (p.startsWith("file://")) android.net.Uri.parse(p).path ?: p else p

  private fun libraryLoads(): Boolean = try {
    System.loadLibrary("sherpa-onnx-jni")
    true
  } catch (e: Throwable) {
    false
  }

  /** Rozbalí espeak-ng-data z aplikace (jednou pro verzi aplikace). */
  private fun espeakDir(): String {
    val dest = File(context.filesDir, "espeak-ng-data")
    val stamp = File(dest, ".verze")
    val version = try {
      context.packageManager.getPackageInfo(context.packageName, 0).lastUpdateTime.toString()
    } catch (e: Exception) {
      "1"
    }
    if (stamp.exists() && stamp.readText() == version) return dest.absolutePath
    dest.deleteRecursively()
    copyAssets("espeak-ng-data", dest)
    stamp.writeText(version)
    return dest.absolutePath
  }

  private fun copyAssets(src: String, dest: File) {
    val am = context.assets
    val list = am.list(src) ?: emptyArray()
    if (list.isEmpty()) {
      dest.parentFile?.mkdirs()
      am.open(src).use { i -> FileOutputStream(dest).use { o -> i.copyTo(o) } }
      return
    }
    dest.mkdirs()
    for (name in list) copyAssets("$src/$name", File(dest, name))
  }

  private fun audioTrack(rate: Int): AudioTrack {
    track?.let { if (trackRate == rate) return it }
    track?.release()
    val min = AudioTrack.getMinBufferSize(rate, AudioFormat.CHANNEL_OUT_MONO, AudioFormat.ENCODING_PCM_FLOAT)
    val t = AudioTrack.Builder()
      .setAudioAttributes(
        AudioAttributes.Builder()
          .setUsage(AudioAttributes.USAGE_MEDIA)
          .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
          .build()
      )
      .setAudioFormat(
        AudioFormat.Builder()
          .setEncoding(AudioFormat.ENCODING_PCM_FLOAT)
          .setSampleRate(rate)
          .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
          .build()
      )
      .setBufferSizeInBytes(min * 2)
      .setTransferMode(AudioTrack.MODE_STREAM)
      .build()
    track = t
    trackRate = rate
    bufferFrames = maxOf(2048, min * 2 / 4)
    return t
  }

  override fun definition() = ModuleDefinition {
    Name("PiperTts")

    Function("isAvailable") { libraryLoads() }

    AsyncFunction("prepareVoice") { onnxPath: String, metaBase64: String, promise: Promise ->
      worker.execute {
        try {
          val f = File(path(onnxPath))
          if (!f.exists()) throw PiperException("Soubor hlasu chybí: ${f.name}")
          FileOutputStream(f, true).use { it.write(Base64.decode(metaBase64, Base64.DEFAULT)) }
          promise.resolve(true)
        } catch (e: Throwable) {
          promise.reject(PiperException("Hlas se nepodařilo připravit: ${e.message}"))
        }
      }
    }

    AsyncFunction("load") { modelPath: String, tokensPath: String, promise: Promise ->
      generator.execute {
        try {
          val key = "$modelPath|$tokensPath"
          if (tts == null || loadedKey != key) {
            if (!libraryLoads()) throw PiperException("Vlastní hlas v tomto telefonu nejde (knihovna je jen pro telefony ARM).")
            tts?.release()
            tts = null
            val cfg = OfflineTtsConfig(
              model = OfflineTtsModelConfig(
                vits = OfflineTtsVitsModelConfig(
                  model = path(modelPath),
                  tokens = path(tokensPath),
                  dataDir = espeakDir(),
                ),
                numThreads = maxOf(1, minOf(4, Runtime.getRuntime().availableProcessors() - 1)),
              ),
              maxNumSentences = 1,
            )
            tts = OfflineTts(config = cfg)
            loadedKey = key
          }
          promise.resolve(tts!!.sampleRate())
        } catch (e: Throwable) {
          promise.reject(PiperException("Hlas se nepodařilo načíst: ${e.message}"))
        }
      }
    }

    // text = věta, která se má přečíst; next = další věta – připraví se, zatímco tahle hraje (čtení bez mezer)
    AsyncFunction("speak") { text: String, speed: Double, next: String?, promise: Promise ->
      val my = generation.get()
      val sp = speed.toFloat().coerceIn(0.5f, 2.0f)
      val fut = synchronized(ahead) { ahead.remove("$sp|$text") } ?: generator.submit<FloatArray> { synth(text, sp, my) }
      if (!next.isNullOrBlank()) {
        synchronized(ahead) {
          ahead.clear()
          ahead["$sp|$next"] = generator.submit<FloatArray> { synth(next, sp, my) }
        }
      }
      worker.execute {
        try {
          val engine = tts ?: throw PiperException("Nejdřív vyberte vlastní hlas.")
          val samples = fut.get()
          if (generation.get() != my) {
            promise.resolve(false)
            return@execute
          }
          val t = audioTrack(engine.sampleRate())
          if (t.playState != AudioTrack.PLAYSTATE_PLAYING) t.play()
          val startHead = t.playbackHeadPosition.toLong() and 0xffffffffL
          // po kouscích (asi 0,1 s), aby šlo hned zastavit; na konci ticho = pauza mezi větami
          val pad = FloatArray(bufferFrames)
          val all = samples + pad
          val step = maxOf(1024, engine.sampleRate() / 10)
          var off = 0
          while (off < all.size && generation.get() == my) {
            val n = minOf(step, all.size - off)
            t.write(all, off, n, AudioTrack.WRITE_BLOCKING)
            off += n
          }
          // počká, až věta dozní (kromě ticha na konci)
          val frames = samples.size.toLong()
          while (generation.get() == my) {
            val played = (t.playbackHeadPosition.toLong() and 0xffffffffL) - startHead
            if (played >= frames || t.playState != AudioTrack.PLAYSTATE_PLAYING) break
            Thread.sleep(15)
          }
          promise.resolve(generation.get() == my)
        } catch (e: Throwable) {
          val cause = (e as? java.util.concurrent.ExecutionException)?.cause ?: e
          promise.reject(PiperException("Čtení vlastním hlasem selhalo: ${cause.message}"))
        }
      }
    }

    Function("stop") {
      generation.incrementAndGet()
      synchronized(ahead) { ahead.clear() }
      track?.let {
        try {
          it.pause()
          it.flush()
        } catch (e: Exception) {
        }
      }
    }

    Function("unload") {
      generation.incrementAndGet()
      generator.execute {
        worker.execute {
          track?.release()
          track = null
        }
        tts?.release()
        tts = null
        loadedKey = ""
      }
    }

    OnDestroy {
      generation.incrementAndGet()
      generator.execute {
        track?.release()
        tts?.release()
      }
      worker.shutdown()
      generator.shutdown()
    }
  }
}
