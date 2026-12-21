<template>
  <div class="files-pane">
    <!-- Top path bar -->
    <div class="files-bar">
      <NInputGroup style="flex: 1; min-width: 0">
        <NInput
          v-model:value="path"
          size="small"
          clearable
          :placeholder="t('files.pathPlaceholder')"
          @keyup.enter="list"
        >
          <template #prefix>
            <Folder :size="13" style="opacity: 0.55" />
          </template>
        </NInput>
        <NButton size="small" type="primary" :loading="loading" @click="list">
          {{ t("files.list") }}
        </NButton>
      </NInputGroup>
      <NTooltip trigger="hover">
        <template #trigger>
          <NButton size="small" secondary :loading="loading" @click="list">
            <template #icon><RefreshCw :size="13" /></template>
          </NButton>
        </template>
        {{ t("files.refresh") }}
      </NTooltip>
    </div>

    <NAlert v-if="error" type="error" :bordered="false" closable style="padding: 6px 10px" @close="error = ''">
      {{ error }}
    </NAlert>

    <!-- Full-height interactive file tree -->
    <div class="tree-card">
      <div class="tree-head">
        <span class="tree-hint">{{ nodes.length ? t("files.browseHint") : t("files.mediaRoot") }}</span>
        <NButton v-if="anyExpanded" size="tiny" text type="primary" @click="collapseAll">
          {{ t("files.collapseAll") }}
        </NButton>
      </div>

      <div class="tree-scroll">
        <template v-if="nodes.length">
          <div
            v-for="row in visibleRows"
            :key="row.node.path"
            class="tree-row"
            :class="{ dir: row.node.isDir }"
            :style="{ paddingLeft: 6 + row.depth * 14 + 'px' }"
            @click="onRow(row.node)"
          >
            <span class="twist">
              <template v-if="row.node.isDir">
                <ChevronDown v-if="row.node.expanded" :size="13" />
                <ChevronRight v-else :size="13" />
              </template>
            </span>
            <FolderOpen v-if="row.node.isDir && row.node.expanded" :size="14" class="ic dir-ic" />
            <Folder v-else-if="row.node.isDir" :size="14" class="ic dir-ic" />
            <FileText v-else :size="14" class="ic" />
            <span class="tname" :title="row.node.path">{{ row.node.name }}</span>
            <span v-if="row.node.loading" class="tloading">…</span>
            <span v-if="!row.node.isDir" class="rowacts">
              <NTooltip v-if="canPreview(row.node.name)" trigger="hover">
                <template #trigger>
                  <button class="rowact-btn" @click.stop="previewNode(row.node)">
                    <Eye :size="13" />
                  </button>
                </template>
                {{ t("files.preview") }}
              </NTooltip>
              <NTooltip trigger="hover">
                <template #trigger>
                  <button class="rowact-btn" @click.stop="downloadNode(row.node)">
                    <Download :size="13" />
                  </button>
                </template>
                {{ t("files.download") }}
              </NTooltip>
            </span>
          </div>
        </template>
        <div v-else-if="!loading" class="tree-empty">
          <NEmpty size="small" :description="listed ? t('files.empty') : t('files.mediaRoot')" />
        </div>
      </div>
    </div>

    <!-- Bottom fixed upload bar -->
    <div class="upload-card">
      <div class="upload-label">
        <Upload :size="13" />
        <span>{{ t("files.uploadLabel") }}</span>
      </div>
      <NInputGroup>
        <NInput v-model:value="upPath" size="small" :placeholder="t('files.uploadPlaceholder')" />
        <NButton size="small" type="primary" secondary :loading="uploading" @click="uploadInput?.click()">
          <template #icon><Upload :size="13" /></template>
          {{ uploading ? t("files.uploading") : t("files.chooseFile") }}
        </NButton>
      </NInputGroup>
      <input ref="uploadInput" type="file" style="display: none" @change="onPick" />
    </div>

    <!-- In-app preview overlay (close via X / backdrop / Esc) -->
    <Teleport to="body">
      <transition name="fmodal">
        <div v-if="preview" class="filemodal" @click.self="closePreview">
          <div class="filemodal-box">
            <header class="filemodal-head">
              <span class="filemodal-name" :title="preview.name">{{ preview.name }}</span>
              <a class="filemodal-act" :href="preview.dlUrl" :download="preview.name" :title="t('files.download')">
                <Download :size="15" />
              </a>
              <button class="filemodal-act" :title="t('detail.close')" @click="closePreview">
                <X :size="15" />
              </button>
            </header>
            <div class="filemodal-body">
              <img v-if="preview.kind === 'image'" :src="preview.url" :alt="preview.name" />
              <video v-else-if="preview.kind === 'video'" :src="preview.url" controls autoplay />
              <audio v-else-if="preview.kind === 'audio'" :src="preview.url" controls autoplay />
              <iframe v-else :src="preview.url" :title="preview.name" />
            </div>
          </div>
        </div>
      </transition>
    </Teleport>
  </div>
</template>

<script setup>
import { computed, onMounted, onUnmounted, ref } from "vue";
import { NAlert, NButton, NEmpty, NInput, NInputGroup, NTooltip } from "naive-ui";
import { ChevronDown, ChevronRight, Download, Eye, FileText, Folder, FolderOpen, RefreshCw, Upload, X } from "lucide-vue-next";
import { filesApi } from "../api/files";
import { useUiI18n } from "../composables/useUiI18n";
import { useToast } from "../composables/useToast";

const props = defineProps({ udid: { type: String, required: true } });
const { t } = useUiI18n();
const { push: toast } = useToast();

const path = ref(".");
const nodes = ref([]);
const listed = ref(false);
const loading = ref(false);
const error = ref("");
const upPath = ref("Downloads");
const uploading = ref(false);
const uploadInput = ref(null);

// Must stay aligned with backend api/files_api.py _SAFE_INLINE_EXTS
// (active content such as .svg / .xml / .html is forced to download).
const KIND = {
  image: new Set(["jpg", "jpeg", "png", "gif", "webp", "bmp", "avif", "ico"]),
  video: new Set(["mp4", "webm", "ogv", "mov", "m4v"]),
  audio: new Set(["mp3", "wav", "m4a", "aac", "oga", "ogg", "flac"]),
  doc: new Set(["txt", "json", "log", "pdf", "csv", "md"]),
};
function kindOf(name) {
  const ext = name.includes(".") ? name.split(".").pop().toLowerCase() : "";
  for (const k of Object.keys(KIND)) if (KIND[k].has(ext)) return k;
  return null;
}
function canPreview(name) {
  return kindOf(name) !== null;
}

const preview = ref(null);
function previewNode(node) {
  preview.value = {
    name: node.name,
    url: filesApi.previewUrl(props.udid, node.path),
    dlUrl: filesApi.pullUrl(props.udid, node.path),
    kind: kindOf(node.name),
  };
}
function closePreview() { preview.value = null; }
function onKey(e) { if (e.key === "Escape") closePreview(); }
onMounted(() => window.addEventListener("keydown", onKey));
onUnmounted(() => window.removeEventListener("keydown", onKey));

function parseTree(text, basePath) {
  const base = basePath && basePath !== "." ? basePath.replace(/\/+$/, "") : "";
  const roots = [];
  const stack = [{ children: roots, depth: -1, path: base }];
  for (const raw of text.split("\n")) {
    const idx = raw.indexOf("|-");
    if (idx < 0) continue;
    const depth = Math.floor(idx / 3);
    let name = raw.slice(idx + 2);
    if (!name) continue;
    const isDir = name.endsWith("/");
    if (isDir) name = name.slice(0, -1);
    while (stack.length > 1 && stack[stack.length - 1].depth >= depth) stack.pop();
    const parent = stack[stack.length - 1];
    const node = {
      name,
      isDir,
      expanded: false,
      children: [],
      path: (parent.path ? parent.path + "/" : "") + name,
    };
    parent.children.push(node);
    if (isDir) stack.push({ children: node.children, depth, path: node.path });
  }
  return roots;
}

const visibleRows = computed(() => {
  const out = [];
  const walk = (list, depth) => {
    for (const node of list) {
      out.push({ node, depth });
      if (node.isDir && node.expanded && node.children && node.children.length) walk(node.children, depth + 1);
    }
  };
  walk(nodes.value, 0);
  return out;
});

const anyExpanded = computed(() => {
  let found = false;
  const walk = (l) => l.forEach((n) => { if (n.expanded) found = true; if (n.children) walk(n.children); });
  walk(nodes.value);
  return found;
});

function fromEntries(entries) {
  return entries.map((entry) => ({
    name: entry.name,
    isDir: !!entry.isDir,
    expanded: false,
    children: entry.isDir ? null : [],
    path: entry.path,
    loading: false,
  }));
}

async function loadDir(dir) {
  const d = await filesApi.tree(props.udid, dir || ".");
  if (Array.isArray(d.entries)) return fromEntries(d.entries);
  return parseTree(d.tree, dir);
}

async function list() {
  loading.value = true;
  error.value = "";
  try {
    nodes.value = await loadDir(path.value || ".");
    listed.value = true;
    if (path.value && path.value !== ".") upPath.value = path.value.replace(/\/+$/, "");
  } catch (e) {
    error.value = e.message;
  } finally {
    loading.value = false;
  }
}

async function onRow(node) {
  if (!node.isDir) {
    downloadNode(node);
    return;
  }
  node.expanded = !node.expanded;
  if (!node.expanded || node.children) return;
  node.loading = true;
  try {
    node.children = await loadDir(node.path);
  } catch (e) {
    error.value = e.message;
    node.expanded = false;
  } finally {
    node.loading = false;
  }
}

function collapseAll() {
  const walk = (l) => l.forEach((n) => { n.expanded = false; if (n.children) walk(n.children); });
  walk(nodes.value);
}

function downloadNode(node) {
  const a = document.createElement("a");
  a.href = filesApi.pullUrl(props.udid, node.path);
  a.download = "";
  a.rel = "noopener";
  document.body.appendChild(a);
  a.click();
  a.remove();
  toast(t("files.downloadDone", { name: node.name }));
}

async function onPick(ev) {
  const file = ev.target.files?.[0];
  ev.target.value = "";
  if (!file) return;
  const dir = (upPath.value || "").replace(/\/+$/, "");
  const dst = dir ? `${dir}/${file.name}` : file.name;
  uploading.value = true;
  error.value = "";
  try {
    await filesApi.push(props.udid, file, dst);
    await list();
  } catch (e) {
    error.value = e.message;
  } finally {
    uploading.value = false;
  }
}
</script>

<style scoped>
.files-pane {
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.files-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 0 0 auto;
}
.tree-card {
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  background: var(--surface-2);
  border: 1px solid var(--border);
  border-radius: 10px;
  overflow: hidden;
}
.tree-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 10px;
  border-bottom: 1px solid var(--border);
  flex: 0 0 auto;
}
.tree-hint {
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.tree-scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  padding: 5px;
}
.tree-row {
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 4px 6px;
  border-radius: 6px;
  font-size: 12px;
  cursor: pointer;
  white-space: nowrap;
  color: var(--text);
  transition: background 0.12s ease;
}
.tree-row:hover {
  background: var(--panel);
}
.tree-row .twist {
  width: 14px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  color: var(--muted);
}
.tree-row .ic {
  flex: 0 0 auto;
  color: var(--muted);
}
.tree-row .dir-ic {
  color: var(--primary);
}
.tree-row .tname {
  overflow: hidden;
  text-overflow: ellipsis;
  font-family: ui-monospace, Consolas, monospace;
  font-size: 11.5px;
}
.tree-row .tloading {
  font-size: 11px;
  color: var(--muted);
}
.tree-row .rowacts {
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 2px;
  flex: 0 0 auto;
  opacity: 0;
  transition: opacity 0.12s ease;
}
.tree-row:hover .rowacts,
.tree-row:focus-within .rowacts {
  opacity: 1;
}
.rowact-btn {
  width: 24px;
  height: 24px;
  min-height: 0;
  padding: 0;
  border: none;
  border-radius: 5px;
  background: transparent;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
}
.rowact-btn:hover {
  background: var(--surface-2);
  color: var(--primary);
}
.tree-empty {
  height: 100%;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 24px 0;
}

.upload-card {
  flex: 0 0 auto;
  display: flex;
  flex-direction: column;
  gap: 6px;
  padding: 10px 11px;
  border-radius: 10px;
  background: var(--surface-2);
  border: 1px solid var(--border);
}
.upload-label {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 11.5px;
  font-weight: 600;
  color: var(--text-strong);
}

/* Preview overlay */
.filemodal {
  position: fixed;
  inset: 0;
  z-index: 1000;
  display: grid;
  place-items: center;
  padding: 24px;
  background: rgba(2, 6, 23, 0.66);
  backdrop-filter: blur(3px);
}
.filemodal-box {
  display: flex;
  flex-direction: column;
  max-width: min(92vw, 1100px);
  max-height: 88vh;
  background: var(--panel-solid);
  border: 1px solid var(--border-strong);
  border-radius: 14px;
  box-shadow: var(--shadow);
  overflow: hidden;
}
.filemodal-head {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 12px;
  border-bottom: 1px solid var(--border);
}
.filemodal-name {
  flex: 1;
  min-width: 0;
  font-size: 0.84rem;
  font-weight: 600;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.filemodal-act {
  flex: 0 0 auto;
  width: 30px;
  height: 30px;
  min-height: 0;
  padding: 0;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: 7px;
  border: 1px solid var(--border-strong);
  background: var(--panel);
  color: var(--muted);
  cursor: pointer;
}
.filemodal-act:hover {
  color: var(--text-strong);
  border-color: var(--primary-2);
}
.filemodal-body {
  display: grid;
  place-items: center;
  overflow: auto;
  padding: 12px;
  background: var(--inset);
}
.filemodal-body img,
.filemodal-body video {
  max-width: 100%;
  max-height: calc(88vh - 120px);
  border-radius: 8px;
  display: block;
}
.filemodal-body audio {
  width: min(80vw, 460px);
}
.filemodal-body iframe {
  width: min(88vw, 900px);
  height: calc(88vh - 120px);
  border: none;
  background: #fff;
  border-radius: 8px;
}
.fmodal-enter-active,
.fmodal-leave-active {
  transition: opacity 0.18s ease;
}
.fmodal-enter-from,
.fmodal-leave-to {
  opacity: 0;
}
</style>
