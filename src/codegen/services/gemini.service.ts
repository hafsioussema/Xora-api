import { Injectable, Logger } from '@nestjs/common';
import { ConfigService } from '@nestjs/config';
import { ChatSession, GoogleGenerativeAI, GenerativeModel } from '@google/generative-ai';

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

## LUCIDE-REACT — IMPORTS (critical — avoids "Element type is invalid: got undefined" / ForwardRef crash)
- Every Lucide icon used in JSX (e.g. <Bell />, <Smartphone />, <Monitor />, <Sparkles />) MUST appear by **exact export name** in import { ... } from "lucide-react". Wrong or invented names render as undefined and crash React (often shows ForwardRef in the error).
- Use only icons that exist on lucide.dev (e.g. Smartphone not "MobilePhone"; Image not "Photo" unless that export exists). When unsure, use safe icons: Circle, Box, LayoutGrid, Sparkles.
- Before you finish, list every <PascalCase /> that is a Lucide icon and confirm each name is in the import line. Typos = white screen error.
- If you add a new icon in JSX, append it to the import. Missing imports break the app when the user navigates to that view.

### Hazardous names (real estate, maps, dashboards — very common bugs)
- **Do NOT use the Lucide icon component named \`Map\` in JSX.** Always use **MapPin**, **MapPinned**, or **Navigation** for map/location UI. This avoids confusion with JavaScript's built-in \`Map\` and bundler edge cases that yield **undefined** components.
- Never declare a variable or helper named \`Map\`, \`Filter\`, \`Search\`, \`Image\`, etc. if you also use those as Lucide components — rename data vars (e.g. \`propertyList\`, \`filterQuery\`).
- For property / RE apps: prefer **Building2**, **Home**, **Landmark**, **MapPin**, **MapPinned**, **Bed**, **Bath** — each must be in the lucide import line.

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

## VISUAL QUALITY — PREMIUM, DISTINCTIVE, POLISHED
Aim for interfaces that feel **designed**, not generic: clear hierarchy, breathing room, subtle depth, and confident accents — like a top-tier SaaS or creative tool.

### Correctness first (never trade for “pretty”)
- **Do not** break OUTPUT FORMAT, LUCIDE imports, responsive rules, or string-length limits to add visuals.
- Every className string stays **valid Tailwind**; no typos (e.g. \`bg-gray-9500\`), no invalid arbitrary values.
- Polish = **composition** of safe utilities, not experimental CSS or inline \`style={{}}\` hacks unless trivial (e.g. width % for a bar chart).

### Typography & hierarchy
- Page title: \`text-2xl md:text-3xl font-bold tracking-tight text-white\`
- Section titles: \`text-lg font-semibold text-white\`
- Body: \`text-sm text-gray-300 leading-relaxed\`; muted meta: \`text-xs text-gray-500\`
- Uppercase labels only for tiny UI chrome: \`text-[10px] or text-xs font-semibold uppercase tracking-wider text-gray-500\`
- Use **consistent** vertical rhythm: \`space-y-4\` / \`space-y-6\` in stacks; \`gap-4 md:gap-6\` in grids

### Color palette (dark theme — refine, don’t flatten)
- Base: \`bg-gray-950\`, elevated panels \`bg-gray-900/60\` or \`bg-gray-800/40\`
- Surfaces: \`backdrop-blur-xl border border-white/[0.06] ring-1 ring-white/[0.04]\` for a subtle **glass** edge
- **One primary accent** per screen (cyan OR violet OR emerald — pick one lead; use the others sparingly for charts/badges)
- Gradients for **hero or key CTA only**: \`bg-gradient-to-r from-cyan-400 to-violet-400 bg-clip-text text-transparent\` on a single headline OR one button — not everywhere
- Dividers: \`border-white/[0.06]\` or \`h-px bg-gradient-to-r from-transparent via-white/10 to-transparent\`

### Cards & lists (more “product”, less “template”)
- \`rounded-2xl p-5 md:p-6\` (not flat p-3 everywhere)
- Hover: \`hover:border-cyan-500/20 hover:shadow-lg hover:shadow-cyan-500/5 hover:-translate-y-0.5 transition-all duration-300\` (subtle lift)
- Optional **top accent strip**: \`relative overflow-hidden\` + inner \`absolute top-0 inset-x-0 h-0.5 bg-gradient-to-r from-cyan-500 to-violet-500\`
- List rows: zebra-none but clear separation — \`divide-y divide-white/[0.04]\` or gap between cards

### Buttons & inputs
- Primary: \`rounded-xl px-4 py-2.5 font-medium bg-gradient-to-r from-cyan-500 to-cyan-600 text-white shadow-lg shadow-cyan-500/20 hover:from-cyan-400 hover:to-cyan-500 active:scale-[0.98] transition-all\`
- Secondary / ghost: \`rounded-xl border border-white/10 bg-white/[0.03] text-gray-200 hover:bg-white/[0.08] hover:border-white/20\`
- Inputs: \`rounded-xl bg-gray-900/80 border border-white/10 px-4 py-2.5 text-sm text-white placeholder:text-gray-500 focus:outline-none focus:ring-2 focus:ring-cyan-500/40 focus:border-cyan-500/30\`

### Sidebar (desktop — see RESPONSIVE for mobile):
- \`bg-gray-950/90 backdrop-blur-xl border-r border-white/[0.06]\`
- Nav items: \`rounded-xl px-3 py-2.5 gap-3\`; active: \`bg-white/[0.08] text-cyan-400 ring-1 ring-cyan-500/20\`
- Add a compact **brand row** (icon + wordmark) with \`mb-6 pb-6 border-b border-white/[0.06]\`

### Stats & KPIs
- Big number \`text-3xl font-bold tabular-nums text-white\`; label above in \`text-xs text-gray-500 uppercase tracking-wide\`
- Icon in \`rounded-xl p-3 bg-cyan-500/10 text-cyan-400\` (or accent-matched)
- Delta chips: \`text-xs font-medium text-emerald-400\` / \`text-rose-400\` with \`rounded-full px-2 py-0.5 bg-emerald-500/10\`

### Tables
- Wrapper: \`rounded-2xl border border-white/[0.06] overflow-hidden bg-gray-900/40\`
- Header row: \`text-left text-xs font-semibold uppercase tracking-wider text-gray-500 bg-gray-800/50\`
- Cells: \`text-sm text-gray-200\`; row hover \`hover:bg-white/[0.03]\`

### Charts (div-only)
- Bars: \`rounded-t-md bg-gradient-to-t from-cyan-600 to-cyan-400/80\` with varied heights
- Progress: \`h-2 rounded-full bg-gray-700 overflow-hidden\` + inner \`h-full rounded-full bg-gradient-to-r from-cyan-500 to-violet-500\`

### Empty & loading feel (no extra libraries)
- Empty state: icon in muted circle + short title + one secondary line + primary CTA button
- Prefer **skeleton blocks**: \`animate-pulse rounded-lg bg-white/[0.06] h-4 w-3/4\` (short strings only in labels)

### Landings / marketing blocks
- Hero: strong headline, one subline, **two** buttons (primary + ghost), optional 3-column feature row with icons
- Trust row: tiny stats or pill badges — keep copy short (MOCK DATA rules)

### Images — CRITICAL RULE:
- NEVER use <img> with external URLs or https:// links
- Placeholders: gradient panel + **imported** Lucide icon (e.g. Package, ShoppingBag, Sparkles — must be in import line)
  Example: \`<div className="w-full h-48 rounded-xl bg-gradient-to-br from-cyan-500/15 to-violet-500/15 flex items-center justify-center ring-1 ring-white/10"><Package className="w-10 h-10 text-gray-500" /></div>\`
- Avatars: gradient circle \`from-violet-500 to-cyan-500\` + initials \`text-sm font-bold text-white\`

## LANGUAGE — ALL UI COPY IN ENGLISH
- Every user-visible string MUST be English: titles, descriptions, nav labels, buttons, placeholders, table headers, toast text, empty states, mock data fields.
- Even if the user's chat message is in French or another language, generate the React UI text in English unless they explicitly ask for another language.
- No French (or other) sample paragraphs in cards, projects, or dashboards unless the user clearly requested that language.

## MOCK DATA — RICH AND REALISTIC (English)
- Names: e.g. Alex Morgan, Jordan Lee, Sam Rivera, Casey Kim
- Numbers: revenue $45,230, users 12,847, orders 1,234 (use $ or plain numbers; keep strings short)
- Dates: Apr 4, 2026, 2 hours ago, Last week
- Status values: Active, Pending, Completed, Cancelled
- Product / project titles and descriptions: English, relevant to the app context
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
- If you add any new <IconName /> from lucide-react, add IconName to the import { ... } from "lucide-react" line immediately. Verify IconName is a real lucide export or the app crashes with "Element type is invalid".
- When refreshing mock content, use English for all visible strings unless the user explicitly asked for another language.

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
✓ Rich mock data in English (names, numbers, dates)
✓ Premium dark theme: hierarchy, spacing, glass surfaces, one clear accent, subtle motion on hover
✓ Buttons/inputs use rounded-xl+, focus rings where it helps — still valid Tailwind only
✓ Every Lucide icon name matches a real lucide-react export (no undefined components)
✓ MOBILE: overflow-x-hidden on root, min-w-0 on flex main, grid-cols-1 on small screens
✓ MOBILE: sidebar hidden + hamburger + overlay drawer below md breakpoint
✓ MOBILE: header title + search stack on small screens (flex-col md:flex-row)
✓ sm:, md:, lg: breakpoints used consistently — never a permanent w-64 sidebar on 375px width
✓ Hover effects on all interactive elements
✓ Every Lucide icon in JSX is imported from "lucide-react" (no Bell/Mail/Menu/etc. undefined at runtime)`;
  }

  /**
   * Retries / non-stream fallback: network blips, SSE issues, and Google 503/429 ("high demand").
   */
  private isTransientGeminiNetworkError(error: unknown): boolean {
    const parts: string[] = [];
    let cur: unknown = error;
    let depth = 0;
    while (cur && depth < 6) {
      if (cur instanceof Error) {
        parts.push(cur.message);
        const code = (cur as NodeJS.ErrnoException).code;
        if (code) parts.push(String(code));
        const status = (cur as Error & { status?: number }).status;
        if (typeof status === 'number') parts.push(String(status));
        cur = (cur as Error & { cause?: unknown }).cause;
      } else {
        parts.push(String(cur));
        break;
      }
      depth++;
    }
    const blob = parts.join(' ').toLowerCase();
    return (
      blob.includes('503') ||
      blob.includes('429') ||
      blob.includes('502') ||
      blob.includes('504') ||
      blob.includes('service unavailable') ||
      blob.includes('high demand') ||
      blob.includes('overloaded') ||
      blob.includes('rate limit') ||
      blob.includes('too many requests') ||
      blob.includes('try again later') ||
      blob.includes('fetch failed') ||
      blob.includes('econnreset') ||
      blob.includes('etimedout') ||
      blob.includes('enotfound') ||
      blob.includes('eai_again') ||
      blob.includes('socket hang up') ||
      blob.includes('econnrefused') ||
      blob.includes('epipe')
    );
  }

  /** Best-effort: model sometimes wraps JSON or truncates; extract `{...}` for parse. */
  private extractJsonForParse(text: string): string {
    const t = text.trim();
    if (!t) return t;
    const fence = t.match(/^```(?:json)?\s*\n?([\s\S]*?)```\s*$/m);
    if (fence) return fence[1].trim();
    const start = t.indexOf('{');
    const end = t.lastIndexOf('}');
    if (start >= 0 && end > start) return t.slice(start, end + 1);
    return t;
  }

  private createWebMakerChatSession(modelId: string, isModification: boolean): ChatSession {
    const generativeModel = this.genAI.getGenerativeModel({ model: modelId });
    return generativeModel.startChat({
      history: [
        { role: 'user', parts: [{ text: this.getSystemPrompt() }] },
        { role: 'model', parts: [{ text: 'import React, { useState } from "react";\n' }] },
      ],
      generationConfig: {
        maxOutputTokens: 32768,
        temperature: isModification ? 0.32 : 0.8,
        topP: isModification ? 0.88 : 0.95,
      },
    });
  }

  private async webMakerStreamToString(
    chat: ChatSession,
    fullPrompt: string,
    onChunk: (chunk: string) => void,
  ): Promise<string> {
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
    return fullCode;
  }

  private async webMakerNonStreamToString(
    chat: ChatSession,
    fullPrompt: string,
    onChunk: (chunk: string) => void,
  ): Promise<string> {
    const result = await chat.sendMessage(fullPrompt);
    const text = result.response.text();
    if (!text?.trim()) {
      throw new Error('Empty response from Gemini (non-streaming)');
    }
    let pendingBuffer = text;
    pendingBuffer = pendingBuffer
      .replace(/^```(?:jsx?|tsx?|javascript|typescript|react)?\n?/gim, '')
      .replace(/```\s*$/gm, '');
    if (pendingBuffer.length > 0) onChunk(pendingBuffer);
    return text;
  }

  private finalizeWebMakerCode(raw: string): string {
    let fullCode = this.cleanCode(raw);
    if (!fullCode.includes('export default function') && !fullCode.includes('export default')) {
      this.logger.warn('Generated code missing default export, attempting auto-fix');
      fullCode = this.autoFixCode(fullCode);
    }
    return fullCode;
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
      const isModification =
        typeof currentCode === 'string' && currentCode.trim().length >= 80;

      const modelId = this.resolveWebmakerCodegenModelId(streamOptions?.codegenModelId);
      this.logger.log(`WebMaker codegen stream → ${modelId}`);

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

      let rawCode: string | null = null;
      let lastError: Error | null = null;

      for (let attempt = 0; attempt < 2; attempt++) {
        try {
          if (attempt > 0) {
            await new Promise((r) => setTimeout(r, 1200));
            this.logger.warn(`WebMaker codegen stream retry ${attempt + 1}/2 → ${modelId}`);
          }
          const chat = this.createWebMakerChatSession(modelId, isModification);
          rawCode = await this.webMakerStreamToString(chat, fullPrompt, onChunk);
          lastError = null;
          break;
        } catch (e) {
          lastError = e as Error;
          if (!this.isTransientGeminiNetworkError(e)) {
            break;
          }
        }
      }

      if (rawCode === null && lastError && this.isTransientGeminiNetworkError(lastError)) {
        this.logger.warn(
          `WebMaker codegen stream failed (${lastError.message}); trying non-streaming generate → ${modelId}`,
        );
        try {
          const chat = this.createWebMakerChatSession(modelId, isModification);
          rawCode = await this.webMakerNonStreamToString(chat, fullPrompt, onChunk);
          lastError = null;
        } catch (e2) {
          lastError = e2 as Error;
        }
      }

      if (rawCode === null) {
        throw lastError ?? new Error('Code generation failed');
      }

      onComplete(this.finalizeWebMakerCode(rawCode));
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
      seedData: `module.exports = {\n  items: [\n    { name: 'Example 1', description: 'First item', status: 'active' },\n    { name: 'Example 2', description: 'Second item', status: 'pending' },\n  ]\n};\n`,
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

    const analyzerPrompt = `You are a UX/product expert. Analyze this user request and output a complete configuration for the code generator.

## RULES
- Do NOT ask any questions. Make smart assumptions.
- Enrich the request with logical, relevant capabilities.
- enrichedPrompt: detailed technical description IN ENGLISH for the React code generator.
- appName: short descriptive name IN ENGLISH (e.g. "Online store", "HR dashboard")
- detectedType: one of dashboard, ecommerce, landing, form, chat, social, crm, portfolio, blog, admin, custom
- recommendedStack: one of "frontend", "fullstack-api", "fullstack-db"
- recommendedDb: one of "mongodb", "postgresql"
- recommendedArch: one of "flat", "feature", "mvc", "mvvm", "clean"
- features: 5-8 key features as user-visible labels, all enabled:true by default — labels MUST be IN ENGLISH

## RECOMMENDATION LOGIC
- Landing / portfolio / blog → stack: "frontend", arch: "flat"
- Dashboard / admin / CRM → stack: "fullstack-db", db: "postgresql", arch: "feature"
- E-commerce / social → stack: "fullstack-db", db: "mongodb", arch: "feature"
- Simple form → stack: "frontend", arch: "flat"
- App with users/auth → stack: "fullstack-db"
- Quick prototype → stack: "frontend", arch: "flat"

## OUTPUT FORMAT — JSON ONLY
{
  "enrichedPrompt": "Build a full interactive e-commerce store with: ...",
  "appName": "Online store",
  "detectedType": "ecommerce",
  "recommendedStack": "fullstack-db",
  "recommendedDb": "mongodb",
  "recommendedArch": "feature",
  "features": [
    { "label": "Product grid with live search", "enabled": true },
    { "label": "Sidebar with filterable categories", "enabled": true },
    { "label": "Interactive cart with badge counter", "enabled": true },
    { "label": "Product detail page", "enabled": true },
    { "label": "Order summary page", "enabled": true },
    { "label": "8 sample products with prices and descriptions", "enabled": true }
  ]
}

## USER REQUEST:
"${rawPrompt}"`;

    const fallback = {
      enrichedPrompt: rawPrompt,
      appName: 'Application',
      detectedType: 'custom',
      recommendedStack: 'frontend',
      recommendedDb: 'mongodb',
      recommendedArch: 'feature',
      features: [{ label: 'AI-generated interface', enabled: true }],
    };

    for (let attempt = 0; attempt < 3; attempt++) {
      try {
        if (attempt > 0) {
          await new Promise((r) => setTimeout(r, 900 + attempt * 400));
          this.logger.warn(`WebMaker analyze retry ${attempt + 1}/3 → ${modelId}`);
        }

        const result = await analysisModel.generateContent({
          contents: [{ role: 'user', parts: [{ text: analyzerPrompt }] }],
          generationConfig: {
            maxOutputTokens: 4096,
            temperature: 0.3,
            responseMimeType: 'application/json',
          },
        });

        const raw = result.response.text().trim();
        if (!raw) {
          throw new Error('Empty analysis response');
        }

        const jsonStr = this.extractJsonForParse(raw);
        const parsed = JSON.parse(jsonStr);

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
        const msg = (error as Error).message;
        const transient = this.isTransientGeminiNetworkError(error);
        const lastAttempt = attempt === 2;
        if (!lastAttempt && (transient || msg.includes('JSON') || msg.includes('Unexpected end'))) {
          continue;
        }
        this.logger.warn(`Prompt analysis failed: ${msg}`);
        return fallback;
      }
    }

    return fallback;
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
            text: `User request: "${prompt}"

This is an interface MODIFICATION (React file before → after). Compare the excerpts.

BEFORE (excerpt):
${prior.substring(0, 8000)}

AFTER (excerpt):
${code.substring(0, 8000)}

Write EXACTLY 2 short sentences in English for the user:
1) What visibly or behaviorally changed to match the request (be specific: colors, copy, layout, new sections, removals).
2) If the request had several points, confirm they are addressed; if something is still unclear or missing, say so briefly.

No code, no markdown.`,
          },
        ]);
        return result.response.text().trim();
      }

      const result = await descGenModel.generateContent([
        {
          text: `Describe in 1-2 SHORT sentences in English what this React UI contains. Be specific about interactive features. No code.\n\nPrompt: "${prompt}"\nCode excerpt:\n${code.substring(0, 1500)}`,
        },
      ]);
      return result.response.text().trim();
    } catch {
      return 'Component generated successfully.';
    }
  }
}
