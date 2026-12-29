import { FolderTree, Mic, Settings, ShieldCheck, Terminal } from 'lucide-react';

const FILES = [
  'speech_to_translate/main.py',
  'speech_to_translate/config.py',
  'speech_to_translate/config.json',
  'speech_to_translate/requirements.txt',
  'speech_to_translate/run_speech_to_translate.bat',
  'speech_to_translate/core/api.py',
  'speech_to_translate/core/audio.py',
  'speech_to_translate/core/azure_speech.py',
  'speech_to_translate/core/flags.py',
  'speech_to_translate/core/injector.py',
  'speech_to_translate/core/inputs.py',
  'speech_to_translate/ui/acrylic.py',
  'speech_to_translate/ui/activity_state.py',
  'speech_to_translate/ui/circular_wave_widget.py',
  'speech_to_translate/ui/dock_geometry.py',
  'speech_to_translate/ui/hud.py',
  'speech_to_translate/ui/settings.py',
  'speech_to_translate/ui/help.py',
  'speech_to_translate/ui/language_dialog.py',
];

export default function App() {
  return (
    <main className="min-h-screen bg-[#1f1f1f] text-slate-100 p-6 md:p-10 font-sans">
      <div className="max-w-4xl mx-auto space-y-6">
        <header className="border border-slate-700/80 bg-[#161b22] rounded-xl p-6 flex flex-col gap-2">
          <div className="flex items-center gap-3">
            <div className="w-10 h-10 rounded-lg bg-cyan-500/15 border border-cyan-400/40 flex items-center justify-center text-cyan-300">
              <Mic className="w-5 h-5" />
            </div>
            <div>
              <h1 className="text-xl font-semibold tracking-tight text-slate-50">
                Speech to Translate
              </h1>
              <p className="text-sm text-slate-400">
                Application de bureau Windows portable en Python / PyQt6
              </p>
            </div>
          </div>
        </header>

        <section className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="border border-slate-700/80 bg-[#161b22] rounded-xl p-5 space-y-2">
            <div className="flex items-center gap-2 text-cyan-300 font-medium">
              <ShieldCheck className="w-4 h-4" />
              <h2>Entité 1 — HUD Tiroir &amp; Languette</h2>
            </div>
            <p className="text-sm text-slate-300 leading-relaxed">
              Deux micro-fenêtres séparées en Acrylique DWM Windows 11 sans crash de redimensionnement, ancrables sur les 4 bords par-dessus la barre des tâches avec spectre FFT 24 bandes.
            </p>
          </div>

          <div className="border border-slate-700/80 bg-[#161b22] rounded-xl p-5 space-y-2">
            <div className="flex items-center gap-2 text-cyan-300 font-medium">
              <Settings className="w-4 h-4" />
              <h2>Entité 2 — Atelier de Configuration</h2>
            </div>
            <p className="text-sm text-slate-300 leading-relaxed">
              Dialogue standard indépendant accessible depuis le System Tray regroupant les réglages (Général, Moteurs IA, Audio WASAPI, Raccourcis &amp; Mode, Apparence) et le guide complet.
            </p>
          </div>
        </section>

        <section className="border border-slate-700/80 bg-[#161b22] rounded-xl p-5 space-y-3">
          <div className="flex items-center gap-2 text-slate-200 font-medium">
            <Terminal className="w-4 h-4 text-cyan-300" />
            <h2>Lancement sous Windows</h2>
          </div>
          <pre className="bg-[#0f172a] border border-slate-800 rounded-lg p-3 text-xs text-cyan-200 overflow-x-auto">
            {`cd speech_to_translate\nrun_speech_to_translate.bat`}
          </pre>
        </section>

        <section className="border border-slate-700/80 bg-[#161b22] rounded-xl p-5 space-y-3">
          <div className="flex items-center gap-2 text-slate-200 font-medium">
            <FolderTree className="w-4 h-4 text-cyan-300" />
            <h2>Modules générés</h2>
          </div>
          <ul className="grid grid-cols-1 sm:grid-cols-2 gap-1.5 text-xs font-mono text-slate-300">
            {FILES.map((file) => (
              <li key={file} className="bg-[#0f172a] border border-slate-800 rounded px-2.5 py-1.5">
                {file}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </main>
  );
}
