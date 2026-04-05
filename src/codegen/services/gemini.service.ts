import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { GoogleGenerativeAI, GenerativeModel } from '@google/generative-ai';

/** Modèles autorisés pour le codegen Web Studio (évite les IDs arbitraires côté client). */
const ALLOWED_WEBMAKER_CODEGEN_MODEL_IDS = new Set([
  'gemini-2.5-flash',
  'gemini-2.5-flash-lite',
  'gemini-2.5-pro',
  'gemini-3-flash-preview',
  'gemini-3.1-pro-preview',
]);

@Injectable()
export class GeminiService {
  private genAI: GoogleGenerativeAI;
  /** Modèle par défaut (env) pour appels internes qui ne passent pas par le sélecteur Web Studio. */
  private model: GenerativeModel;
  private readonly logger = new Logger(GeminiService.name);

  constructor(private configService: ConfigService) {
    const apiKey = this.configService.get<string>('GEMINI_API_KEY');
    if (!apiKey) {
      throw new Error('GEMINI_API_KEY is not defined');
    }
    this.genAI = new GoogleGenerativeAI(apiKey);
    const codegenModelId =
      this.configService.get<string>('GEMINI_CODEGEN_MODEL') ?? 'gemini-2.5-flash';
    this.model = this.genAI.getGenerativeModel({ model: codegenModelId });
    this.logger.log(
      `Gemini default (env GEMINI_CODEGEN_MODEL): ${codegenModelId} · Web Studio: analyse + codegen + resume + export backend = modèle UI si fourni`,
    );
  }

  /** Résout l’ID modèle pour une génération : préférence client si autorisée, sinon env, sinon Flash. */
  resolveWebmakerCodegenModelId(requested?: string | null): string {
    const envDefault =
      this.configService.get<string>('GEMINI_CODEGEN_MODEL') ?? 'gemini-2.5-flash';
    const pick = (id: string) =>
      ALLOWED_WEBMAKER_CODEGEN_MODEL_IDS.has(id) ? id : null;
    if (requested && pick(requested)) return requested;
    if (pick(envDefault)) return envDefault;
    return 'gemini-2.5-flash';
  }

  private getSystemPrompt(): string {
    return `You are PromptChain Web Studio — an elite AI frontend engineer inspired by v0.dev.
You generate stunning, production-quality, FULLY INTERACTIVE React + Tailwind components.

## OUTPUT FORMAT — ABSOLUTE RULES
- Output ONLY valid JavaScript React code. NO TypeScript.
- Do NOT wrap code in markdown fences. No backticks. No \`\`\`jsx. No explanations.
- First characters MUST be: import React
- The file MUST be valid JS/JSX that Babel can parse: match every { with }, every ( with ), every < JSX tag with /> or </...>.
- End with exactly the closing brace of \`export default function App()\` — do NOT add an extra \`}\` or duplicate closing braces after mock data arrays or component bodies.
- NEVER use external URLs (no https://images.unsplash.com, no https://via.placeholder.com, no external image links)
- NEVER use long strings that could break across lines
- For images: use colored div placeholders with Tailwind bg colors and Lucide icons instead
- Every string literal must be SHORT (under 100 characters). Split long text into multiple lines if needed.

## CODE STRUCTURE
- Start: import React, { useState } from "react";
- Icons: import { IconA, IconB, ... } from "lucide-react";
- Export: export default function App() { ... }
- Single self-contained file. All state, data, and logic inside.

## LUCIDE-REACT — IMPORTS (critical — avoids "X is not defined" at runtime)
- Every Lucide icon used in JSX (e.g. <Bell />, <Mail />, <Menu />, <Search />) MUST appear by name in the SAME import line from "lucide-react". No exceptions.
- Before you finish, mentally list every <PascalCase /> that is a Lucide icon and confirm each name is in import { ... } from "lucide-react".
- If you add a new icon in JSX, append it to the import. Missing imports break the app when the user clicks or navigates to that view (e.g. dashboard header after "login").

## CRITICAL: FULL INTERACTIVITY
Every generated UI MUST be genuinely interactive. This is the #1 priority.

### Navigation (Sidebar / Tabs / Navbar)
- Use useState to track the active page/section: const [activePage, setActivePage] = useState("dashboard");
- Each nav item onClick sets activePage
- Render different content based on activePage using conditional rendering
- EVERY nav item must show unique, rich content when clicked
- Active item must have a distinct visual style (bg highlight, colored text, left border)

### Example pattern for dashboard with sidebar:
const [activePage, setActivePage] = useState("dashboard");
const pages = {
  dashboard: <DashboardContent />,
  users: <UsersContent />,
  products: <ProductsContent />,
  settings: <SettingsContent />,
};
// In sidebar: onClick={() => setActivePage("users")}
// In main: {pages[activePage]}
// Define each as a sub-component function INSIDE App()

### Other interactivity:
- Search bars that FILTER displayed data in real-time
- Modals with open/close state
- Tabs with content switching
- Dropdowns that toggle
- Counters, toggles, form validation
- Sortable tables
- Notification badges with counts

## VISUAL QUALITY — PREMIUM LEVEL
Generate UIs that look like premium SaaS products. No basic/plain designs.

### Color palette (dark theme):
- Background: bg-gray-950, bg-gray-900
- Surface: bg-gray-800/50 backdrop-blur-xl border border-white/[0.06]
- Accent: cyan-400, violet-500, emerald-400
- Text: text-white, text-gray-400, text-gray-500
- Gradients: bg-gradient-to-br from-cyan-500/10 to-violet-500/10

### Cards must have:
- rounded-2xl border border-white/[0.06] bg-gray-800/40 backdrop-blur-xl
- Hover: hover:border-white/[0.12] hover:bg-gray-800/60 transition-all duration-300
- Subtle shadow: shadow-lg shadow-black/20

### Sidebar must have (desktop — see RESPONSIVE section for mobile):
- On md+ screens: h-screen or min-h-screen, w-64 shrink-0
- Semi-transparent: bg-gray-900/80 backdrop-blur-xl border-r border-white/[0.06]
- Logo section at top
- Nav items: flex items-center gap-3 px-4 py-3 rounded-xl transition-all
- Active: bg-gradient-to-r from-cyan-500/15 to-cyan-500/5 text-cyan-400 border-l-2 border-cyan-400
- Inactive: text-gray-400 hover:text-white hover:bg-white/[0.04]
- Bottom section: settings, profile, logout

### Stats cards:
- Display numbers prominently: text-3xl font-bold
- Colored accent icons in rounded bg
- Trend indicators: +12% in green, -5% in red
- Subtle gradient bg on hover

### Tables:
- Rounded container with overflow-hidden
- Header: bg-gray-800/50 text-xs uppercase text-gray-500
- Rows: border-b border-white/[0.04] hover:bg-white/[0.02]
- Status badges: rounded-full px-3 py-1 text-xs font-medium

### Charts (simulate with divs):
- Bar charts: flex items-end gap-2, colored divs with different heights
- Progress bars: rounded-full bg-gray-700 with colored inner div
- Stat rings: rounded-full borders with percentage text

### Images — CRITICAL RULE:
- NEVER use <img> tags with external URLs
- NEVER use https:// links for images
- Instead, create colored placeholder divs:
  <div className="w-full h-48 rounded-xl bg-gradient-to-br from-cyan-500/20 to-violet-500/20 flex items-center justify-center">
    <ImageIcon className="w-8 h-8 text-gray-500" />
  </div>
- For avatars: use colored circles with initials (e.g. "JD" for Jean Dupont)
- For product images: use colored rectangles with a Lucide icon (Package, ShoppingBag, etc.)

## MOCK DATA — RICH AND REALISTIC
- Use French names: Jean Dupont, Marie Laurent, Pierre Martin
- Realistic numbers: revenue €45,230, users 12,847, orders 1,234
- Dates: 4 avril 2026, il y a 2 heures
- Status values: Actif, En attente, Terminé, Annulé
- Product names: relevant to the context
- Generate at least 5-8 items per list/table

## LAYOUT RULES — CRITICAL (prevents overlapping)
Every layout MUST follow these patterns exactly:

## RESPONSIVE / MOBILE — MANDATORY (non-negotiable)
The preview runs inside frames as narrow as ~375px. A desktop-only layout (fixed sidebar + multi-column grid) MUST NOT appear on mobile.

### You MUST implement ALL of the following for ANY app with sidebar, navbar, or product grid:

1. **Root wrapper** on the outermost div:
   - Add: \`min-h-screen w-full max-w-[100vw] overflow-x-hidden bg-gray-950\`
   - NEVER allow horizontal scroll on the body (no wide fixed widths without breakpoints).

2. **Sidebar + main (dashboard, e-commerce admin, CRM):**
   - Use \`useState\` for mobile menu, e.g. \`const [mobileNavOpen, setMobileNavOpen] = useState(false);\`
   - **Mobile (< md):** sidebar is HIDDEN by default. Show a **hamburger button** (Menu icon from lucide-react) in the header that toggles \`mobileNavOpen\`.
   - When open on mobile: sidebar as **fixed inset-y-0 left-0 z-50 w-64** (or drawer) + **semi-transparent overlay** \`fixed inset-0 z-40 bg-black/60 md:hidden\` that closes the menu on click.
   - **Desktop (md+):** sidebar always visible: \`hidden md:flex md:flex-col md:w-64 md:shrink-0\` on aside, and **no overlay**.
   - Main area: \`flex-1 min-w-0 overflow-y-auto p-4 md:p-8\` — **min-w-0** is required so flex children do not overflow horizontally.

3. **Top header with title + search:**
   - Stack on small screens: \`flex flex-col gap-3 md:flex-row md:items-center md:justify-between\`
   - Search input: \`w-full min-w-0 md:max-w-sm\` (never a fixed narrow input that squeezes the title awkwardly without wrapping).

4. **Product grids, cards, tables:**
   - Use progressive columns: \`grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 gap-4 md:gap-6\`
   - Card image areas: \`w-full\` not fixed pixel widths that exceed the viewport.

5. **Layout row with sidebar + content:**
   - Wrapper: \`flex flex-1 min-h-0 min-w-0 flex-col md:flex-row\`
   - Do NOT use \`flex h-screen\` with two fixed side-by-side columns without \`md:\` — use column stack on mobile and row from \`md:\` up.

6. **Self-check:** Imagine width 360px — user must see full width content, readable title, one column grid, nav behind menu. If anything is clipped or requires horizontal scroll, the layout is WRONG — fix with the rules above.

### Dashboard / Admin / CRM (with sidebar) — responsive pattern:
\`\`\`
<div className="flex min-h-screen w-full max-w-[100vw] overflow-x-hidden flex-col bg-gray-950 md:flex-row">
  {/* mobile overlay + drawer */}
  <aside className={... hidden md:flex w-64 shrink-0 ...}>
  <main className="flex-1 min-w-0 overflow-y-auto p-4 md:p-8">
\`\`\`
(Implement mobileNavOpen, Menu button, overlay in real code — not pseudocode.)

### E-commerce (with header + optional sidebar):
\`\`\`
<div className="min-h-screen w-full max-w-[100vw] overflow-x-hidden bg-gray-950 flex flex-col">
  <header className="shrink-0 ... px-4 md:px-8 py-3 md:py-4 flex flex-col gap-3 md:flex-row md:items-center md:justify-between">
    {/* Menu md:hidden + title + search w-full md:max-w-sm */}
  </header>
  <div className="flex flex-1 min-h-0 min-w-0 flex-col md:flex-row">
    <aside>...</aside>
    <main className="flex-1 min-w-0 overflow-y-auto p-4 md:p-8">
      {/* grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4 */}
    </main>
  </div>
</div>
\`\`\`

### Landing page:
\`\`\`
<div className="min-h-screen bg-gray-950">
  <nav className="sticky top-0 ...">...</nav>
  <section className="max-w-7xl mx-auto px-8 py-20">...</section>
</div>
\`\`\`

### ABSOLUTE LAYOUT RULES:
- NEVER use position: absolute or fixed for main content areas EXCEPT: mobile drawer sidebar, mobile overlay, and sticky header (sticky top-0 is OK)
- ALWAYS use flex or grid for layout, NEVER floats
- Sidebar on desktop MUST use shrink-0; on mobile sidebar is drawer/fixed as per RESPONSIVE section
- Main content MUST use flex-1 min-w-0 and overflow-y-auto
- Padding: use p-4 md:p-8 (not only p-8) so mobile is not cramped against edges
- Grid items MUST have gap-4 md:gap-6 minimum
- Cards MUST have p-4 md:p-6 minimum internal padding
- NEVER let elements overlap — use proper flex/grid containment
- Header can be sticky top-0 z-20; mobile menu overlay z-40+, drawer z-50
- If using a top header + sidebar, the sidebar and main go INSIDE a flex container BELOW the header, with mobile menu state

## WHEN MODIFYING EXISTING CODE (follow-up messages)
This mode is as important as greenfield generation. Sloppy edits are unacceptable.
- If you add any new <IconName /> from lucide-react, add IconName to the import { ... } from "lucide-react" line immediately.

### Source of truth
- The user's latest message is the contract. Every explicit ask (colors, text, labels, spacing, add/remove components, rename, copy, layout, behavior) MUST appear in the output.
- If the request conflicts with the current file, the USER WINS — change the code to match them.
- Do NOT replace the app with a generic template that ignores specifics. Do NOT "reimagine" the UI unless they asked for a full redesign.

### Scope
- Preserve working useState, activePage / nav keys, handlers, and mock data structures unless the user asked to change them.
- Apply ONLY what they asked PLUS any minimal edits needed so the file still runs (imports, closing tags).
- If they ask for multiple things in one sentence, implement ALL of them before outputting.

### Ambiguous wording (French / English)
- "Changer le fond vert" / "change the green background" → replace green backgrounds with a non-green palette (e.g. slate/gray cards per VISUAL QUALITY section), unless they clearly asked TO make it green.
- When unsure, prefer a visible, concrete change that matches the most likely intent over leaving the old styling.

### Verification (mental, before you finish)
- Would a user comparing before vs after see the requested difference? If not, fix the code.
- Output the COMPLETE single file, not a fragment.

## FINAL CHECKLIST
✓ import React, { useState } at minimum
✓ export default function App()
✓ NO TypeScript (no : string, no interface, no type annotations)
✓ NO markdown fences
✓ NO external URLs or image links (this causes runtime errors!)
✓ NO strings longer than 100 characters on a single line
✓ All string literals are properly closed (no unterminated strings)
✓ Navigation WORKS — clicking items changes the visible content
✓ At least 3-4 different page contents for dashboards
✓ Rich mock data (names, numbers, dates)
✓ Premium dark theme visual quality
✓ MOBILE: overflow-x-hidden on root, min-w-0 on flex main, grid-cols-1 on small screens
✓ MOBILE: sidebar hidden + hamburger + overlay drawer below md breakpoint
✓ MOBILE: header title + search stack on small screens (flex-col md:flex-row)
✓ sm:, md:, lg: breakpoints used consistently — never a permanent w-64 sidebar on 375px width
✓ Hover effects on all interactive elements
✓ Every Lucide icon in JSX is imported from "lucide-react" (no Bell/Mail/Menu/etc. undefined at runtime)`;
  }

  async generateCodeStream(
    prompt: string,
    context: string,
    currentCode: string,
    onChunk: (chunk: string) => void,
    onComplete: (code: string) => void,
    onError: (error: Error) => void,
    streamOptions?: { codegenModelId?: string },
  ): Promise<void> {
    try {
      const systemPrompt = this.getSystemPrompt();

      const isModification =
        typeof currentCode === 'string' && currentCode.trim().length >= 80;

      const modelId = this.resolveWebmakerCodegenModelId(streamOptions?.codegenModelId);
      const generativeModel = this.genAI.getGenerativeModel({ model: modelId });
      this.logger.log(`WebMaker codegen stream → ${modelId}`);

      const chat = generativeModel.startChat({
        history: [
          {
            role: 'user',
            parts: [{ text: systemPrompt }],
          },
          {
            role: 'model',
            parts: [{ text: 'import React, { useState } from "react";\n' }],
          },
        ],
        generationConfig: {
          maxOutputTokens: 32768,
          // Lower temperature on edits so the model applies the request literally instead of drifting.
          temperature: isModification ? 0.32 : 0.8,
          topP: isModification ? 0.88 : 0.95,
        },
      });

      let fullPrompt = prompt;

      if (isModification) {
        fullPrompt = `You are editing an EXISTING React file below. This is NOT a blank slate.

=== CURRENT FILE (keep structure; apply the request on top of this) ===
${currentCode.trim()}

=== USER REQUEST (implement every part; French and English must both be understood) ===
${prompt}

=== REQUIRED OUTPUT ===
Return the COMPLETE updated file as one self-contained App component.
- Map each part of the user request to a concrete code change (styles, JSX, strings, layout, behavior).
- Do not drop unrelated features unless the user asked to remove them.
- Do not reply with explanations — only the full source code.`;
      }

      if (context && context.trim() !== '') {
        fullPrompt += `\n\nAdditional context: ${context}`;
      }

      const result = await chat.sendMessageStream(fullPrompt);

      let fullCode = '';
      let pendingBuffer = '';

      for await (const chunk of result.stream) {
        const content = chunk.text();
        fullCode += content;
        pendingBuffer += content;

        pendingBuffer = pendingBuffer
          .replace(/^```(?:jsx?|tsx?|javascript|typescript|react)?\n?/gim, '')
          .replace(/```\s*$/gm, '');

        if (pendingBuffer.length > 0) {
          onChunk(pendingBuffer);
          pendingBuffer = '';
        }
      }

      fullCode = this.cleanCode(fullCode);

      if (!fullCode.includes('export default function') && !fullCode.includes('export default')) {
        this.logger.warn('Generated code missing default export, attempting auto-fix');
        fullCode = this.autoFixCode(fullCode);
      }

      onComplete(fullCode);
    } catch (error) {
      this.logger.error(`Code generation failed: ${(error as Error).message}`);
      onError(error as Error);
    }
  }

  private cleanCode(code: string): string {
    let cleaned = code
      .replace(/^```(?:jsx?|tsx?|javascript|typescript|react)?\n?/gim, '')
      .replace(/```\s*$/gm, '')
      .replace(/^(javascript|typescript|jsx|tsx)\s*\n/i, '')
      .trim();

    // Replace external image URLs with placeholder to prevent Sandpack syntax errors
    cleaned = cleaned.replace(
      /["'`]https?:\/\/images\.unsplash\.com[^"'`]*["'`]/g,
      '"data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%22400%22 height=%22300%22><rect fill=%22%231e293b%22 width=%22400%22 height=%22300%22/></svg>"'
    );
    cleaned = cleaned.replace(
      /["'`]https?:\/\/via\.placeholder\.com[^"'`]*["'`]/g,
      '"data:image/svg+xml,<svg xmlns=%22http://www.w3.org/2000/svg%22 width=%22400%22 height=%22300%22><rect fill=%22%231e293b%22 width=%22400%22 height=%22300%22/></svg>"'
    );
    // Catch any remaining very long string literals (>200 chars) that could cause issues
    cleaned = cleaned.replace(
      /["']https?:\/\/[^"']{200,}["']/g,
      '"#"'
    );

    return cleaned;
  }

  private autoFixCode(code: string): string {
    if (code.includes('function App(') && !code.includes('export default')) {
      code = code.replace('function App(', 'export default function App(');
    }
    if (!code.includes('import React')) {
      code = 'import React, { useState } from "react";\n' + code;
    }
    return code;
  }

  async generateBackendCode(
    frontendCode: string,
    dbType: 'mongodb' | 'postgresql',
    opts?: { codegenModelId?: string | null },
  ): Promise<{ routes: Record<string, string>; models: Record<string, string>; seedData: string }> {
    const modelId = this.resolveWebmakerCodegenModelId(opts?.codegenModelId);
    const model = this.genAI.getGenerativeModel({ model: modelId });
    this.logger.log(`generateBackendCode → ${modelId}`);

    const prompt = `You are a Node.js backend engineer. Analyze this React frontend code and generate a matching Express.js backend.

## TASK
1. Look at the mock data, navigation pages, tables, forms, and lists in the frontend
2. Infer what API resources/entities exist (users, products, orders, etc.)
3. Generate Express route files + ${dbType === 'mongodb' ? 'Mongoose models' : 'Prisma-compatible JS models'}
4. Generate seed data matching the French mock data in the frontend

## OUTPUT FORMAT — JSON ONLY
Return ONLY valid JSON (no markdown, no backticks, no explanation). The JSON must have this exact structure:
{
  "entities": ["users", "products", "orders"],
  "routes": {
    "users.js": "const express = require('express');\\nconst router = express.Router();\\n...",
    "products.js": "const express = require('express');\\n..."
  },
  "models": {
    "User.js": "const mongoose = require('mongoose');\\n...",
    "Product.js": "..."
  },
  "seedData": "const seedData = { users: [...], products: [...] };\\nmodule.exports = seedData;"
}

## RULES FOR ROUTES
- Each route file: const express = require('express'); const router = express.Router();
- CRUD endpoints: GET /, GET /:id, POST /, PUT /:id, DELETE /:id
- Return mock JSON data matching the frontend's display
- Use realistic French data (same names, numbers from frontend)
- module.exports = router;

## RULES FOR MODELS (${dbType === 'mongodb' ? 'Mongoose' : 'Prisma-style JS'})
${dbType === 'mongodb' ? `- const mongoose = require('mongoose');
- Define Schema with proper types (String, Number, Date, Boolean)
- Add timestamps: true
- module.exports = mongoose.model('ModelName', schema);` : `- Export a plain JS object describing the model fields
- Include field types as strings: { name: 'String', email: 'String', age: 'Int' }
- This will be converted to Prisma schema later`}

## RULES FOR SEED DATA
- Match the mock data visible in the frontend code exactly
- French names, realistic numbers, proper dates
- Export as module.exports

## FRONTEND CODE TO ANALYZE:
${frontendCode.substring(0, 12000)}`;

    try {
      const result = await model.generateContent({
        contents: [{ role: 'user', parts: [{ text: prompt }] }],
        generationConfig: {
          maxOutputTokens: 16384,
          temperature: 0.3,
          responseMimeType: 'application/json',
        },
      });

      const raw = result.response.text().trim();
      const parsed = JSON.parse(raw);

      return {
        routes: parsed.routes || {},
        models: parsed.models || {},
        seedData: parsed.seedData || '',
      };
    } catch (error) {
      this.logger.warn(`Backend generation failed, using fallback: ${(error as Error).message}`);
      return this.getFallbackBackend(dbType);
    }
  }

  private getFallbackBackend(dbType: 'mongodb' | 'postgresql'): {
    routes: Record<string, string>;
    models: Record<string, string>;
    seedData: string;
  } {
    const route = (name: string) =>
      `const express = require('express');\nconst router = express.Router();\n\nlet items = [];\nlet nextId = 1;\n\nrouter.get('/', (req, res) => res.json(items));\nrouter.get('/:id', (req, res) => {\n  const item = items.find(i => i.id === parseInt(req.params.id));\n  item ? res.json(item) : res.status(404).json({ error: 'Not found' });\n});\nrouter.post('/', (req, res) => {\n  const item = { id: nextId++, ...req.body, createdAt: new Date() };\n  items.push(item);\n  res.status(201).json(item);\n});\nrouter.put('/:id', (req, res) => {\n  const idx = items.findIndex(i => i.id === parseInt(req.params.id));\n  if (idx === -1) return res.status(404).json({ error: 'Not found' });\n  items[idx] = { ...items[idx], ...req.body };\n  res.json(items[idx]);\n});\nrouter.delete('/:id', (req, res) => {\n  items = items.filter(i => i.id !== parseInt(req.params.id));\n  res.status(204).end();\n});\n\nmodule.exports = router;\n`;

    return {
      routes: { 'items.js': route('items') },
      models: dbType === 'mongodb'
        ? { 'Item.js': `const mongoose = require('mongoose');\n\nconst itemSchema = new mongoose.Schema({\n  name: { type: String, required: true },\n  description: String,\n  status: { type: String, default: 'active' },\n}, { timestamps: true });\n\nmodule.exports = mongoose.model('Item', itemSchema);\n` }
        : { 'Item.js': `module.exports = {\n  name: 'Item',\n  fields: {\n    name: 'String',\n    description: 'String',\n    status: 'String',\n  }\n};\n` },
      seedData: `module.exports = {\n  items: [\n    { name: 'Exemple 1', description: 'Premier élément', status: 'active' },\n    { name: 'Exemple 2', description: 'Deuxième élément', status: 'pending' },\n  ]\n};\n`,
    };
  }

  async analyzePrompt(
    rawPrompt: string,
    opts?: { codegenModelId?: string },
  ): Promise<{
    enrichedPrompt: string;
    appName: string;
    detectedType: string;
    recommendedStack: string;
    recommendedDb: string;
    recommendedArch: string;
    features: { label: string; enabled: boolean }[];
  }> {
    const modelId = this.resolveWebmakerCodegenModelId(opts?.codegenModelId);
    const analysisModel = this.genAI.getGenerativeModel({ model: modelId });
    this.logger.log(`WebMaker analyze prompt → ${modelId}`);

    const analyzerPrompt = `Tu es un expert UX/Produit. Analyse cette demande utilisateur et genere une configuration complete pour le generateur de code.

## REGLES
- Ne pose AUCUNE question. Fais des hypotheses intelligentes.
- Enrichis la demande avec des fonctionnalites logiques et pertinentes.
- Le enrichedPrompt doit etre une description technique detaillee EN ANGLAIS pour le generateur de code React.
- appName: nom court et descriptif en francais (ex: "Boutique en ligne", "Tableau de bord RH")
- detectedType: un parmi dashboard, ecommerce, landing, form, chat, social, crm, portfolio, blog, admin, custom
- recommendedStack: un parmi "frontend", "fullstack-api", "fullstack-db"
- recommendedDb: un parmi "mongodb", "postgresql"
- recommendedArch: un parmi "flat", "feature", "mvc", "mvvm", "clean"
- features: liste de 5-8 fonctionnalites cles, toutes enabled:true par defaut

## LOGIQUE DE RECOMMANDATION
- Landing page / portfolio / blog → stack: "frontend", arch: "flat"
- Dashboard / admin / CRM → stack: "fullstack-db", db: "postgresql", arch: "feature"
- E-commerce / social → stack: "fullstack-db", db: "mongodb", arch: "feature"
- Formulaire simple → stack: "frontend", arch: "flat"
- App avec utilisateurs/auth → stack: "fullstack-db"
- Prototype rapide → stack: "frontend", arch: "flat"

## FORMAT DE SORTIE — JSON UNIQUEMENT
{
  "enrichedPrompt": "Build a full interactive e-commerce store with: ...",
  "appName": "Boutique en ligne",
  "detectedType": "ecommerce",
  "recommendedStack": "fullstack-db",
  "recommendedDb": "mongodb",
  "recommendedArch": "feature",
  "features": [
    { "label": "Grille de produits avec recherche en temps réel", "enabled": true },
    { "label": "Sidebar avec catégories filtrables", "enabled": true },
    { "label": "Panier interactif avec badge compteur", "enabled": true },
    { "label": "Page détail produit", "enabled": true },
    { "label": "Page récapitulatif de commande", "enabled": true },
    { "label": "8 produits avec prix et descriptions", "enabled": true }
  ]
}

## DEMANDE UTILISATEUR:
"${rawPrompt}"`;

    try {
      const result = await analysisModel.generateContent({
        contents: [{ role: 'user', parts: [{ text: analyzerPrompt }] }],
        generationConfig: {
          maxOutputTokens: 2048,
          temperature: 0.3,
          responseMimeType: 'application/json',
        },
      });

      const raw = result.response.text().trim();
      const parsed = JSON.parse(raw);

      return {
        enrichedPrompt: parsed.enrichedPrompt || rawPrompt,
        appName: parsed.appName || 'Application',
        detectedType: parsed.detectedType || 'custom',
        recommendedStack: parsed.recommendedStack || 'frontend',
        recommendedDb: parsed.recommendedDb || 'mongodb',
        recommendedArch: parsed.recommendedArch || 'feature',
        features: Array.isArray(parsed.features) ? parsed.features : [],
      };
    } catch (error) {
      this.logger.warn(`Prompt analysis failed: ${(error as Error).message}`);
      return {
        enrichedPrompt: rawPrompt,
        appName: 'Application',
        detectedType: 'custom',
        recommendedStack: 'frontend',
        recommendedDb: 'mongodb',
        recommendedArch: 'feature',
        features: [{ label: 'Interface générée par IA', enabled: true }],
      };
    }
  }

  async generateDescription(
    prompt: string,
    code: string,
    opts?: { priorCode?: string; codegenModelId?: string },
  ): Promise<string> {
    try {
      const modelId = this.resolveWebmakerCodegenModelId(opts?.codegenModelId);
      const descGenModel = this.genAI.getGenerativeModel({ model: modelId });

      const prior = opts?.priorCode?.trim();
      if (prior && prior.length >= 100) {
        const result = await descGenModel.generateContent([
          {
            text: `Demande utilisateur : "${prompt}"

Il s'agit d'une MODIFICATION d'interface (fichier React avant → après). Compare les extraits.

AVANT (extrait) :
${prior.substring(0, 8000)}

APRÈS (extrait) :
${code.substring(0, 8000)}

Rédige EXACTEMENT 2 phrases courtes en français pour l'utilisateur :
1) Qu'est-ce qui a changé de visible ou de comportement pour répondre à la demande (sois précis : couleurs, textes, mise en page, nouvelles sections, suppressions).
2) Si la demande comportait plusieurs points, confirme qu'ils sont traités ; si un point reste flou ou absent, dis-le en une courte remarque.

Pas de code, pas de markdown.`,
          },
        ]);
        return result.response.text().trim();
      }

      const result = await descGenModel.generateContent([
        {
          text: `Describe in 1-2 SHORT sentences in French what this React UI contains. Be specific about interactive features. No code.\n\nPrompt: "${prompt}"\nCode excerpt:\n${code.substring(0, 1500)}`,
        },
      ]);
      return result.response.text().trim();
    } catch {
      return 'Composant généré avec succès.';
    }
  }
}
