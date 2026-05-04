# ============================================
# Stage 1: Build 
# ============================================
FROM node:22-alpine AS builder

WORKDIR /app

# Copy dependency manifests first (layer caching)
COPY package.json package-lock.json* .npmrc* ./

# Install ALL dependencies (with --ignore-scripts since we only use safe JS deps now)
RUN npm install --ignore-scripts \
	&& npm cache clean --force \
	&& rm -rf /root/.npm

# Copy source code + config files needed for build
COPY tsconfig.json nest-cli.json ./
COPY src/ ./src/

# Build NestJS project (increase heap for large codebase)
ENV NODE_OPTIONS="--max-old-space-size=4096"
RUN npx nest build

# ============================================
# Stage 2: Production Dependencies Only
# ============================================
FROM node:22-alpine AS deps

WORKDIR /app

# Copy dependency manifests
COPY package.json package-lock.json* .npmrc* ./

# Install only production dependencies securely and cleanly
RUN npm install --omit=dev --ignore-scripts && npm cache clean --force

# ============================================
# Stage 3: Production (Clean image)
# ============================================
FROM node:22-alpine AS production

WORKDIR /app

# Copy dependency manifests
COPY package.json package-lock.json* .npmrc* ./

# Copy built production node_modules from deps stage
COPY --from=deps /app/node_modules ./node_modules

# Copy built output from builder stage
COPY --from=builder /app/dist ./dist

# Copy runtime n8n templates used by N8nService file loading
COPY --from=builder /app/src/n8n_templates ./dist/n8n_templates

# Copy nest-cli.json (needed for JSON asset resolution at runtime)
COPY nest-cli.json ./

# Create uploads directory
RUN mkdir -p uploads

# Set environment
ENV NODE_ENV=production

EXPOSE 3001

# Run the application
CMD ["node", "dist/main.js"]
