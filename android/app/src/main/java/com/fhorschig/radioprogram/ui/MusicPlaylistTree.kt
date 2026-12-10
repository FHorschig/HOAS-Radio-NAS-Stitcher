package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.KeyboardArrowRight
import androidx.compose.material.icons.filled.AudioFile
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.ExpandMore
import androidx.compose.material.icons.filled.Folder
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Search
import androidx.compose.material.icons.filled.UnfoldLess
import androidx.compose.material.icons.filled.UnfoldMore
import androidx.compose.material3.Checkbox
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TriStateCheckbox
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBg
import com.fhorschig.radioprogram.ui.theme.SlateBorder

enum class MusicTreeSort {
    NAME_ASC,
    NAME_DESC,
    SELECTED_FIRST,
}

data class MusicSelectionState(
    val selectedDirs: Set<String> = emptySet(),
    val selectedFiles: Set<String> = emptySet(),
    val excludedFiles: Set<String> = emptySet(),
)

data class MusicTreeDirNode(
    val path: String,
    val name: String,
    val subdirs: List<MusicTreeDirNode>,
    val files: List<String>,
)

sealed class VisibleTreeRow {
    data class DirRow(
        val path: String,
        val name: String,
        val depth: Int,
        val expanded: Boolean,
        val selectedCount: Int,
        val totalCount: Int,
        val state: ToggleableState,
    ) : VisibleTreeRow()

    data class FileRow(
        val relPath: String,
        val fileName: String,
        val depth: Int,
        val selected: Boolean,
    ) : VisibleTreeRow()
}

private fun normalizeRelPath(raw: String): String =
    raw.replace('\\', '/').trimStart('/')

private fun isUnderDir(path: String, dirPath: String): Boolean {
    if (dirPath.isEmpty()) return true
    return path.startsWith("$dirPath/")
}

fun isMusicFileSelected(relPath: String, selection: MusicSelectionState): Boolean {
    val norm = normalizeRelPath(relPath)
    if (norm in selection.excludedFiles) return false
    if (norm in selection.selectedFiles) return true
    return selection.selectedDirs.any { dir -> isUnderDir(norm, dir) }
}

fun countSelectedMusicFiles(allFiles: List<String>, selection: MusicSelectionState): Int =
    allFiles.count { isMusicFileSelected(it, selection) }

fun dirSelectionState(
    dirPath: String,
    allFiles: List<String>,
    selection: MusicSelectionState,
): ToggleableState {
    var total = 0
    var selected = 0
    for (f in allFiles) {
        val norm = normalizeRelPath(f)
        if (isUnderDir(norm, dirPath)) {
            total += 1
            if (isMusicFileSelected(norm, selection)) {
                selected += 1
            }
        }
    }
    return when {
        total == 0 || selected == 0 -> ToggleableState.Off
        selected == total -> ToggleableState.On
        else -> ToggleableState.Indeterminate
    }
}

fun toggleMusicDir(
    dirPath: String,
    allFiles: List<String>,
    selection: MusicSelectionState,
): MusicSelectionState {
    val normDir = normalizeRelPath(dirPath).trimEnd('/')
    val current = dirSelectionState(normDir, allFiles, selection)
    val dirs = selection.selectedDirs.toMutableSet()
    val files = selection.selectedFiles.toMutableSet()
    val excluded = selection.excludedFiles.toMutableSet()

    val normalizedFiles = allFiles.map(::normalizeRelPath)
    val matchingFiles = normalizedFiles.filter { isUnderDir(it, normDir) }

    if (current == ToggleableState.On) {
        dirs.removeAll { d -> d == normDir || (normDir.isEmpty() || d.startsWith("$normDir/")) }
        files.removeAll { f -> isUnderDir(f, normDir) }
        val coveredByAncestor = dirs.any { ancestor ->
            ancestor.isEmpty() || normDir.startsWith("$ancestor/")
        }
        if (coveredByAncestor) {
            excluded.addAll(matchingFiles)
        } else {
            excluded.removeAll { f -> isUnderDir(f, normDir) }
        }
    } else {
        excluded.removeAll { f -> isUnderDir(f, normDir) }
        files.removeAll { f -> isUnderDir(f, normDir) }
        dirs.removeAll { d -> d != normDir && (normDir.isEmpty() || d.startsWith("$normDir/")) }
        val coveredByAncestor = dirs.any { ancestor ->
            ancestor != normDir && (ancestor.isEmpty() || normDir.startsWith("$ancestor/"))
        }
        if (!coveredByAncestor) {
            dirs.add(normDir)
        }
    }
    return MusicSelectionState(
        selectedDirs = dirs,
        selectedFiles = files,
        excludedFiles = excluded,
    )
}

fun toggleMusicFile(
    relPath: String,
    selection: MusicSelectionState,
): MusicSelectionState {
    val norm = normalizeRelPath(relPath)
    val dirs = selection.selectedDirs.toMutableSet()
    val files = selection.selectedFiles.toMutableSet()
    val excluded = selection.excludedFiles.toMutableSet()
    val coveredByDir = dirs.any { d -> isUnderDir(norm, d) }

    if (isMusicFileSelected(norm, selection)) {
        files.remove(norm)
        if (coveredByDir) {
            excluded.add(norm)
        }
    } else {
        excluded.remove(norm)
        if (!coveredByDir) {
            files.add(norm)
        }
    }
    return MusicSelectionState(
        selectedDirs = dirs,
        selectedFiles = files,
        excludedFiles = excluded,
    )
}

private class MutableDirNode(val path: String, val name: String) {
    val subdirs = linkedMapOf<String, MutableDirNode>()
    val files = mutableListOf<String>()
}

fun buildMusicDirTree(allFiles: List<String>): MusicTreeDirNode {
    val root = MutableDirNode("", "")
    for (raw in allFiles) {
        val norm = normalizeRelPath(raw)
        if (norm.isBlank()) continue
        val parts = norm.split("/")
        var cur = root
        val pathParts = mutableListOf<String>()
        for (i in 0 until parts.lastIndex) {
            val seg = parts[i]
            if (seg.isBlank()) continue
            pathParts.add(seg)
            val subPath = pathParts.joinToString("/")
            cur = cur.subdirs.getOrPut(seg) { MutableDirNode(subPath, seg) }
        }
        cur.files.add(norm)
    }

    fun freeze(node: MutableDirNode): MusicTreeDirNode = MusicTreeDirNode(
        path = node.path,
        name = node.name,
        subdirs = node.subdirs.values.map(::freeze),
        files = node.files.distinct(),
    )

    return freeze(root)
}

fun filterMusicTree(node: MusicTreeDirNode, query: String): MusicTreeDirNode? {
    val q = query.trim().lowercase()
    if (q.isEmpty()) return node
    if (node.path.isNotEmpty() && node.name.lowercase().contains(q)) {
        return node
    }
    val matchedSubdirs = node.subdirs.mapNotNull { filterMusicTree(it, q) }
    val matchedFiles = node.files.filter { it.lowercase().contains(q) }
    if (node.path.isEmpty() || matchedSubdirs.isNotEmpty() || matchedFiles.isNotEmpty()) {
        return node.copy(subdirs = matchedSubdirs, files = matchedFiles)
    }
    return null
}

private fun countNodeFiles(
    node: MusicTreeDirNode,
    selection: MusicSelectionState,
): Pair<Int, Int> {
    var selected = 0
    var total = 0
    for (f in node.files) {
        total += 1
        if (isMusicFileSelected(f, selection)) selected += 1
    }
    for (sub in node.subdirs) {
        val (subSel, subTot) = countNodeFiles(sub, selection)
        selected += subSel
        total += subTot
    }
    return selected to total
}

fun collectAllDirPaths(node: MusicTreeDirNode): List<String> {
    val out = mutableListOf<String>()
    fun walk(n: MusicTreeDirNode) {
        if (n.path.isNotEmpty()) out.add(n.path)
        n.subdirs.forEach(::walk)
    }
    walk(node)
    return out
}

fun flattenVisibleTree(
    root: MusicTreeDirNode,
    selection: MusicSelectionState,
    sort: MusicTreeSort,
    expandedDirs: Map<String, Boolean>,
    forceExpandAll: Boolean,
): List<VisibleTreeRow> {
    val rows = mutableListOf<VisibleTreeRow>()

    fun sortDirs(dirs: List<MusicTreeDirNode>): List<MusicTreeDirNode> = when (sort) {
        MusicTreeSort.NAME_ASC -> dirs.sortedBy { it.name.lowercase() }
        MusicTreeSort.NAME_DESC -> dirs.sortedByDescending { it.name.lowercase() }
        MusicTreeSort.SELECTED_FIRST -> dirs.sortedWith(
            compareByDescending<MusicTreeDirNode> {
                val (sel, tot) = countNodeFiles(it, selection)
                when {
                    tot > 0 && sel == tot -> 2
                    sel > 0 -> 1
                    else -> 0
                }
            }.thenBy { it.name.lowercase() }
        )
    }

    fun sortFiles(files: List<String>): List<String> = when (sort) {
        MusicTreeSort.NAME_ASC -> files.sortedBy { it.substringAfterLast('/').lowercase() }
        MusicTreeSort.NAME_DESC -> files.sortedByDescending { it.substringAfterLast('/').lowercase() }
        MusicTreeSort.SELECTED_FIRST -> files.sortedWith(
            compareByDescending<String> { isMusicFileSelected(it, selection) }
                .thenBy { it.substringAfterLast('/').lowercase() }
        )
    }

    fun visitChildren(node: MusicTreeDirNode, depth: Int) {
        for (sub in sortDirs(node.subdirs)) {
            val (sel, tot) = countNodeFiles(sub, selection)
            val state = when {
                tot == 0 || sel == 0 -> ToggleableState.Off
                sel == tot -> ToggleableState.On
                else -> ToggleableState.Indeterminate
            }
            val expanded = forceExpandAll || (expandedDirs[sub.path] ?: false)
            rows.add(
                VisibleTreeRow.DirRow(
                    path = sub.path,
                    name = sub.name,
                    depth = depth,
                    expanded = expanded,
                    selectedCount = sel,
                    totalCount = tot,
                    state = state,
                )
            )
            if (expanded) {
                visitChildren(sub, depth + 1)
            }
        }
        for (file in sortFiles(node.files)) {
            rows.add(
                VisibleTreeRow.FileRow(
                    relPath = file,
                    fileName = file.substringAfterLast('/'),
                    depth = depth,
                    selected = isMusicFileSelected(file, selection),
                )
            )
        }
    }

    visitChildren(root, depth = 0)
    return rows
}

internal fun computeExpandAllTarget(
    allDirPaths: List<String>,
    expandedDirs: Map<String, Boolean>,
): Boolean = allDirPaths.none { expandedDirs[it] == true }

@OptIn(ExperimentalLayoutApi::class)
@Composable
fun MusicPlaylistTree(
    strings: AppStrings,
    allFiles: List<String>,
    selection: MusicSelectionState,
    loading: Boolean,
    onSelectionChange: (MusicSelectionState) -> Unit,
    onRefresh: (() -> Unit)? = null,
    modifier: Modifier = Modifier,
) {
    var search by remember { mutableStateOf("") }
    var sort by remember { mutableStateOf(MusicTreeSort.NAME_ASC) }
    val expandedDirs = remember(allFiles) { mutableStateMapOf<String, Boolean>() }
    val listScrollState = rememberScrollState()

    val fullTree = remember(allFiles) { buildMusicDirTree(allFiles) }
    val filteredTree = remember(fullTree, search) {
        filterMusicTree(fullTree, search) ?: MusicTreeDirNode("", "", emptyList(), emptyList())
    }
    val allDirPaths = remember(fullTree) { collectAllDirPaths(fullTree) }
    val selectedTotal = remember(allFiles, selection) { countSelectedMusicFiles(allFiles, selection) }
    val rows = remember(filteredTree, selection, sort, expandedDirs.toMap(), search) {
        flattenVisibleTree(
            root = filteredTree,
            selection = selection,
            sort = sort,
            expandedDirs = expandedDirs,
            forceExpandAll = search.isNotBlank(),
        )
    }

    Column(
        modifier = modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(6.dp),
    ) {
        OutlinedTextField(
            value = search,
            onValueChange = { search = it },
            placeholder = { Text(strings.searchMusicFiles) },
            leadingIcon = { Icon(Icons.Default.Search, contentDescription = null) },
            trailingIcon = {
                if (search.isNotEmpty()) {
                    IconButton(onClick = { search = "" }) {
                        Icon(Icons.Default.Close, contentDescription = null)
                    }
                }
            },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )

        FlowRow(
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalArrangement = Arrangement.spacedBy(4.dp),
        ) {
            FilterChip(
                selected = sort == MusicTreeSort.NAME_ASC,
                onClick = { sort = MusicTreeSort.NAME_ASC },
                label = { Text(strings.sortNameAsc) },
            )
            FilterChip(
                selected = sort == MusicTreeSort.NAME_DESC,
                onClick = { sort = MusicTreeSort.NAME_DESC },
                label = { Text(strings.sortNameDesc) },
            )
            FilterChip(
                selected = sort == MusicTreeSort.SELECTED_FIRST,
                onClick = { sort = MusicTreeSort.SELECTED_FIRST },
                label = { Text(strings.sortSelectedFirst) },
            )
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "$selectedTotal / ${allFiles.size} ${strings.musicSelectedCount}",
                style = MaterialTheme.typography.labelMedium,
                color = SkyAccent,
                fontWeight = FontWeight.SemiBold,
            )
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (allDirPaths.isNotEmpty()) {
                    val shouldExpand = computeExpandAllTarget(allDirPaths, expandedDirs)
                    IconButton(
                        onClick = {
                            allDirPaths.forEach { expandedDirs[it] = shouldExpand }
                        },
                    ) {
                        Icon(
                            imageVector = if (shouldExpand) {
                                Icons.Default.UnfoldMore
                            } else {
                                Icons.Default.UnfoldLess
                            },
                            contentDescription = if (shouldExpand) {
                                strings.expandAll
                            } else {
                                strings.collapseAll
                            },
                        )
                    }
                }
                if (onRefresh != null) {
                    IconButton(onClick = onRefresh, enabled = !loading) {
                        Icon(
                            Icons.Default.Refresh,
                            contentDescription = strings.refreshShort,
                            modifier = Modifier.size(18.dp),
                        )
                    }
                }
            }
        }

        Surface(
            modifier = Modifier
                .fillMaxWidth()
                .heightIn(min = 80.dp, max = 260.dp),
            shape = MaterialTheme.shapes.small,
            color = SlateBg,
            border = BorderStroke(1.dp, SlateBorder),
        ) {
            when {
                loading -> {
                    Text(
                        text = strings.loadingItems,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(12.dp),
                    )
                }

                rows.isEmpty() -> {
                    Text(
                        text = strings.noMatchingFiles,
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                        modifier = Modifier.padding(12.dp),
                    )
                }

                else -> {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .verticalScroll(listScrollState)
                            .padding(vertical = 4.dp),
                    ) {
                        rows.forEach { row ->
                            when (row) {
                                is VisibleTreeRow.DirRow -> {
                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .clickable {
                                                expandedDirs[row.path] = !row.expanded
                                            }
                                            .padding(
                                                start = (4 + row.depth * 14).dp,
                                                end = 8.dp,
                                                top = 2.dp,
                                                bottom = 2.dp,
                                            ),
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Icon(
                                            imageVector = if (row.expanded) {
                                                Icons.Default.ExpandMore
                                            } else {
                                                Icons.AutoMirrored.Filled.KeyboardArrowRight
                                            },
                                            contentDescription = null,
                                            modifier = Modifier.size(18.dp),
                                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                        TriStateCheckbox(
                                            state = row.state,
                                            onClick = {
                                                onSelectionChange(
                                                    toggleMusicDir(row.path, allFiles, selection)
                                                )
                                            },
                                        )
                                        Icon(
                                            imageVector = Icons.Default.Folder,
                                            contentDescription = null,
                                            modifier = Modifier
                                                .size(16.dp)
                                                .padding(end = 4.dp),
                                            tint = SkyAccent,
                                        )
                                        Text(
                                            text = row.name,
                                            style = MaterialTheme.typography.bodySmall,
                                            fontWeight = FontWeight.Medium,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f),
                                        )
                                        Text(
                                            text = "${row.selectedCount}/${row.totalCount}",
                                            style = MaterialTheme.typography.labelSmall,
                                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                    }
                                }

                                is VisibleTreeRow.FileRow -> {
                                    Row(
                                        modifier = Modifier
                                            .fillMaxWidth()
                                            .clickable {
                                                onSelectionChange(toggleMusicFile(row.relPath, selection))
                                            }
                                            .padding(
                                                start = (22 + row.depth * 14).dp,
                                                end = 8.dp,
                                                top = 1.dp,
                                                bottom = 1.dp,
                                            ),
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Checkbox(
                                            checked = row.selected,
                                            onCheckedChange = {
                                                onSelectionChange(toggleMusicFile(row.relPath, selection))
                                            },
                                        )
                                        Icon(
                                            imageVector = Icons.Default.AudioFile,
                                            contentDescription = null,
                                            modifier = Modifier
                                                .size(15.dp)
                                                .padding(end = 4.dp),
                                            tint = MaterialTheme.colorScheme.onSurfaceVariant,
                                        )
                                        Text(
                                            text = row.fileName,
                                            style = MaterialTheme.typography.bodySmall,
                                            maxLines = 1,
                                            overflow = TextOverflow.Ellipsis,
                                            modifier = Modifier.weight(1f),
                                        )
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }
}
