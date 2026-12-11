package com.fhorschig.radioprogram.media

import android.content.Context
import android.content.Intent
import android.media.MediaMetadataRetriever
import android.net.Uri
import android.provider.DocumentsContract
import androidx.documentfile.provider.DocumentFile
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import uniffi.radio_core.FileMetadataRow
import uniffi.radio_core.RadioCore
import java.util.concurrent.ConcurrentHashMap

data class LocalAudioFile(
    val relPath: String,
    val contentUri: Uri,
    val mtimeMs: Long,
    val sizeBytes: Long,
)

internal data class SafChildRow(
    val docId: String,
    val name: String,
    val mimeType: String,
    val mtimeMs: Long,
    val sizeBytes: Long,
)

internal data class SafClassifiedChildren(
    val subdirs: List<Pair<String, String>>,
    val audioFiles: List<Triple<String, String, SafChildRow>>,
)

class SafMediaLibrary(
    private val context: Context,
    private val core: RadioCore,
) {
    companion object {
        internal const val FOLDER_CACHE_TTL_MS = 5 * 60_000L
        internal const val DIR_MIME_TYPE = "vnd.android.document/directory"

        internal val AUDIO_EXTENSIONS = setOf(
            ".mp3",
            ".flac",
            ".m4a",
            ".m4b",
            ".aac",
            ".ogg",
            ".oga",
            ".opus",
            ".wav",
            ".weba",
            ".webm",
        )

        internal fun isCacheFresh(expiresAtMs: Long, nowMs: Long, fileCount: Int): Boolean =
            fileCount > 0 && nowMs < expiresAtMs

        internal fun isAudioFilename(name: String): Boolean {
            if (name.startsWith(".")) return false
            val dot = name.lastIndexOf('.')
            if (dot <= 0) return false
            return name.substring(dot).lowercase() in AUDIO_EXTENSIONS
        }

        internal fun classifySafChildren(
            rows: List<SafChildRow>,
            prefix: String,
        ): SafClassifiedChildren {
            val sorted = rows
                .filter { it.name.isNotBlank() && !it.name.startsWith(".") }
                .sortedBy { it.name.lowercase() }
            val subdirs = mutableListOf<Pair<String, String>>()
            val audioFiles = mutableListOf<Triple<String, String, SafChildRow>>()
            for (row in sorted) {
                val rel = if (prefix.isEmpty()) row.name else "$prefix/${row.name}"
                if (row.mimeType == DIR_MIME_TYPE) {
                    subdirs.add(row.docId to rel)
                } else if (isAudioFilename(row.name)) {
                    audioFiles.add(Triple(row.docId, rel, row))
                }
            }
            return SafClassifiedChildren(subdirs, audioFiles)
        }
    }

    private data class FolderCacheEntry(
        val expiresAtMs: Long,
        val files: List<LocalAudioFile>,
    )

    private val uriIndex = ConcurrentHashMap<String, LocalAudioFile>()
    private val folderCache = ConcurrentHashMap<String, FolderCacheEntry>()
    private val childProjection = arrayOf(
        DocumentsContract.Document.COLUMN_DOCUMENT_ID,
        DocumentsContract.Document.COLUMN_DISPLAY_NAME,
        DocumentsContract.Document.COLUMN_MIME_TYPE,
        DocumentsContract.Document.COLUMN_LAST_MODIFIED,
        DocumentsContract.Document.COLUMN_SIZE,
    )

    fun takePersistentPermission(treeUri: Uri) {
        val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION
        try {
            context.contentResolver.takePersistableUriPermission(treeUri, flags)
        } catch (_: SecurityException) {
            // Some OEM pickers already hold read permission without persistable flag
        }
    }

    fun formatTreeLabel(treeUriString: String?): String {
        if (treeUriString.isNullOrBlank()) return ""
        return try {
            val uri = Uri.parse(treeUriString)
            val doc = DocumentFile.fromTreeUri(context, uri)
            doc?.name ?: uri.lastPathSegment ?: treeUriString
        } catch (_: Exception) {
            treeUriString
        }
    }

    fun invalidateFolder(treeUriString: String?) {
        if (!treeUriString.isNullOrBlank()) {
            folderCache.remove(treeUriString)
        }
    }

    suspend fun scanFolder(
        treeUriString: String?,
        forceRefresh: Boolean = false,
    ): List<LocalAudioFile> = withContext(Dispatchers.IO) {
        if (treeUriString.isNullOrBlank()) return@withContext emptyList()
        val nowMs = System.currentTimeMillis()
        if (!forceRefresh) {
            folderCache[treeUriString]?.let { entry ->
                if (isCacheFresh(entry.expiresAtMs, nowMs, entry.files.size)) {
                    return@withContext entry.files
                }
            }
        }
        val treeUri = try {
            Uri.parse(treeUriString)
        } catch (_: Exception) {
            return@withContext emptyList()
        }
        val found = mutableListOf<LocalAudioFile>()
        val usedFastQuery = runCatching {
            DocumentsContract.getTreeDocumentId(treeUri)?.let { rootDocId ->
                walkTreeViaQuery(treeUri, rootDocId, found)
            } ?: false
        }.getOrDefault(false)
        if (!usedFastQuery) {
            found.clear()
            val root = DocumentFile.fromTreeUri(context, treeUri)
                ?: return@withContext emptyList()
            walkTree(root, "", found)
        }
        found.sortBy { it.relPath }
        val previous = folderCache.put(
            treeUriString,
            FolderCacheEntry(System.currentTimeMillis() + FOLDER_CACHE_TTL_MS, found),
        )
        val newPaths = found.mapTo(HashSet(found.size)) { it.relPath }
        previous?.files?.forEach { old ->
            if (old.relPath !in newPaths) {
                uriIndex.remove(scopedKey(treeUriString, old.relPath), old)
                uriIndex.remove(old.relPath, old)
            }
        }
        for (item in found) {
            uriIndex[scopedKey(treeUriString, item.relPath)] = item
            uriIndex[item.relPath] = item
        }
        found
    }

    private fun scopedKey(treeUriString: String, relPath: String): String =
        "$treeUriString\u0000$relPath"

    private fun walkTreeViaQuery(
        treeUri: Uri,
        rootDocId: String,
        out: MutableList<LocalAudioFile>,
    ): Boolean {
        val stack = ArrayDeque<Pair<String, String>>()
        stack.addLast(rootDocId to "")
        while (stack.isNotEmpty()) {
            val (dirDocId, prefix) = stack.removeLast()
            val rows = queryChildRows(treeUri, dirDocId)
            if (rows == null) {
                if (dirDocId == rootDocId) return false
                continue
            }
            val classified = classifySafChildren(rows, prefix)
            for ((subDocId, rel) in classified.subdirs.asReversed()) {
                stack.addLast(subDocId to rel)
            }
            for ((docId, rel, row) in classified.audioFiles) {
                out.add(
                    LocalAudioFile(
                        relPath = rel,
                        contentUri = DocumentsContract.buildDocumentUriUsingTree(treeUri, docId),
                        mtimeMs = row.mtimeMs,
                        sizeBytes = row.sizeBytes,
                    )
                )
            }
        }
        return true
    }

    private fun queryChildRows(treeUri: Uri, dirDocId: String): List<SafChildRow>? {
        val childrenUri = DocumentsContract.buildChildDocumentsUriUsingTree(treeUri, dirDocId)
        return runCatching {
            context.contentResolver.query(childrenUri, childProjection, null, null, null)?.use { cursor ->
                val idCol = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DOCUMENT_ID)
                val nameCol = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_DISPLAY_NAME)
                val mimeCol = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_MIME_TYPE)
                val modCol = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_LAST_MODIFIED)
                val sizeCol = cursor.getColumnIndex(DocumentsContract.Document.COLUMN_SIZE)
                if (idCol < 0 || nameCol < 0) return@use null
                val rows = ArrayList<SafChildRow>(cursor.count.coerceAtLeast(0))
                while (cursor.moveToNext()) {
                    val docId = cursor.getString(idCol) ?: continue
                    val name = cursor.getString(nameCol) ?: continue
                    val mime = if (mimeCol >= 0) cursor.getString(mimeCol).orEmpty() else ""
                    val mtime = if (modCol >= 0 && !cursor.isNull(modCol)) cursor.getLong(modCol) else 0L
                    val size = if (sizeCol >= 0 && !cursor.isNull(sizeCol)) cursor.getLong(sizeCol) else 0L
                    rows.add(SafChildRow(docId, name, mime, mtime, size))
                }
                rows
            }
        }.getOrNull()
    }

    private fun walkTree(
        dir: DocumentFile,
        prefix: String,
        out: MutableList<LocalAudioFile>,
    ) {
        val raw = runCatching { dir.listFiles() }.getOrNull() ?: return
        val children = raw.sortedBy { it.name.orEmpty().lowercase() }
        for (child in children) {
            val name = child.name ?: continue
            if (name.startsWith(".")) continue
            val rel = if (prefix.isEmpty()) name else "$prefix/$name"
            if (child.isDirectory) {
                walkTree(child, rel, out)
            } else if (isAudioFilename(name)) {
                out.add(
                    LocalAudioFile(
                        relPath = rel,
                        contentUri = child.uri,
                        mtimeMs = child.lastModified(),
                        sizeBytes = child.length(),
                    )
                )
            }
        }
    }

    fun resolveContentUri(relPath: String, treeUriString: String? = null): Uri? {
        if (!treeUriString.isNullOrBlank()) {
            uriIndex[scopedKey(treeUriString, relPath)]?.contentUri?.let { return it }
        }
        return uriIndex[relPath]?.contentUri
    }

    suspend fun getDurations(
        files: List<LocalAudioFile>,
        probeMissingLimit: Int = 35,
    ): Map<String, Double> = withContext(Dispatchers.IO) {
        if (files.isEmpty()) return@withContext emptyMap()
        val paths = files.map { it.relPath }
        val cached = try {
            core.getFileMetadataMany(paths)
        } catch (_: Exception) {
            emptyMap()
        }
        val result = mutableMapOf<String, Double>()
        val toProbe = mutableListOf<LocalAudioFile>()

        for (file in files) {
            val mtimeNs = file.mtimeMs * 1_000_000L
            val row = cached[file.relPath]
            if (row != null && row.mtimeNs == mtimeNs && row.fileSize == file.sizeBytes) {
                row.durationSec?.let { if (it > 0.0) result[file.relPath] = it }
            } else if (toProbe.size < probeMissingLimit) {
                toProbe.add(file)
            }
        }

        if (toProbe.isNotEmpty()) {
            val newRows = mutableListOf<FileMetadataRow>()
            for (file in toProbe) {
                val dur = probeDurationSec(file.contentUri)
                if (dur != null && dur > 0.0) {
                    result[file.relPath] = dur
                }
                newRows.add(
                    FileMetadataRow(
                        filePath = file.relPath,
                        mtimeNs = file.mtimeMs * 1_000_000L,
                        fileSize = file.sizeBytes,
                        durationSec = dur,
                    )
                )
            }
            try {
                core.upsertFileMetadataMany(newRows)
            } catch (_: Exception) {
                // Non-fatal metadata cache write failure
            }
        }
        result
    }

    private fun probeDurationSec(uri: Uri): Double? {
        val retriever = MediaMetadataRetriever()
        return try {
            retriever.setDataSource(context, uri)
            val ms = retriever
                .extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)
                ?.toLongOrNull()
            if (ms != null && ms > 0L) ms / 1000.0 else null
        } catch (_: Exception) {
            null
        } finally {
            try {
                retriever.release()
            } catch (_: Exception) {
            }
        }
    }
}
