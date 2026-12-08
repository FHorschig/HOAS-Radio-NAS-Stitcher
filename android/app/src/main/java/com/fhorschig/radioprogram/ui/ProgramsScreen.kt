package com.fhorschig.radioprogram.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material.icons.filled.Edit
import androidx.compose.material.icons.filled.FileDownload
import androidx.compose.material.icons.filled.FileUpload
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.ExposedDropdownMenuBox
import androidx.compose.material3.ExposedDropdownMenuDefaults
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.MenuAnchorType
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import com.fhorschig.radioprogram.i18n.AppStrings
import com.fhorschig.radioprogram.ui.theme.EmeraldOk
import com.fhorschig.radioprogram.ui.theme.RoseErr
import com.fhorschig.radioprogram.ui.theme.SkyAccent
import com.fhorschig.radioprogram.ui.theme.SlateBorder
import com.fhorschig.radioprogram.ui.theme.SlateSurface
import uniffi.radio_core.ProgramCreateInput
import uniffi.radio_core.ProgramSummary
import uniffi.radio_core.ProgramsList
import uniffi.radio_core.Source

@Composable
fun ProgramsScreen(
    strings: AppStrings,
    programsList: ProgramsList?,
    sources: List<Source>,
    onActivate: (String) -> Unit,
    onEdit: (String) -> Unit,
    onCreate: (ProgramCreateInput) -> Unit,
    onDelete: (String) -> Unit,
    onExportAll: () -> Unit,
    onExportProgram: (ProgramSummary) -> Unit,
    onImportJson: () -> Unit,
) {
    var showCreate by remember { mutableStateOf(false) }
    var deleteTarget by remember { mutableStateOf<ProgramSummary?>(null) }

    val programs = programsList?.programs.orEmpty()
    val activeId = programsList?.activeProgramId.orEmpty()
    val sourceById = remember(sources) { sources.associateBy { it.id } }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .padding(horizontal = 16.dp),
    ) {
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(top = 12.dp, bottom = 8.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = strings.programsHeading,
                style = MaterialTheme.typography.titleLarge,
                fontWeight = FontWeight.Bold,
            )
            FilledTonalButton(
                onClick = { showCreate = true },
                enabled = sources.isNotEmpty(),
            ) {
                Icon(Icons.Default.Add, contentDescription = null)
                Text(" ${strings.newProgram}")
            }
        }

        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(bottom = 10.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedButton(
                onClick = onExportAll,
                modifier = Modifier.weight(1f),
            ) {
                Icon(Icons.Default.FileUpload, contentDescription = null)
                Text(" ${strings.exportJson}")
            }
            OutlinedButton(
                onClick = onImportJson,
                modifier = Modifier.weight(1f),
            ) {
                Icon(Icons.Default.FileDownload, contentDescription = null)
                Text(" ${strings.importJson}")
            }
        }

        LazyColumn(
            modifier = Modifier.fillMaxSize(),
            contentPadding = PaddingValues(bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            items(programs, key = { it.id }) { prog ->
                val isActive = prog.id == activeId
                Card(
                    modifier = Modifier.fillMaxWidth(),
                    colors = CardDefaults.cardColors(containerColor = SlateSurface),
                    border = BorderStroke(
                        width = if (isActive) 1.5.dp else 1.dp,
                        color = if (isActive) SkyAccent else SlateBorder,
                    ),
                ) {
                    Column(modifier = Modifier.padding(16.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(
                                text = prog.name,
                                style = MaterialTheme.typography.titleMedium,
                                fontWeight = FontWeight.SemiBold,
                            )
                            if (isActive) {
                                Surface(
                                    color = EmeraldOk.copy(alpha = 0.2f),
                                    shape = MaterialTheme.shapes.small,
                                ) {
                                    Row(
                                        modifier = Modifier.padding(horizontal = 8.dp, vertical = 4.dp),
                                        verticalAlignment = Alignment.CenterVertically,
                                    ) {
                                        Icon(
                                            Icons.Default.CheckCircle,
                                            contentDescription = null,
                                            tint = EmeraldOk,
                                        )
                                        Text(
                                            text = " ${strings.activeBadge}",
                                            color = EmeraldOk,
                                            style = MaterialTheme.typography.labelMedium,
                                            fontWeight = FontWeight.Bold,
                                        )
                                    }
                                }
                            }
                        }

                        Spacer(Modifier.height(6.dp))
                        val defName = sourceById[prog.defaultSourceId]?.name ?: prog.defaultSourceId
                        val fbName = sourceById[prog.fallbackSourceId]?.name ?: prog.fallbackSourceId
                        Text(
                            text = "${strings.defaultSource}: $defName",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Text(
                            text = "${strings.fallbackSource}: $fbName · ${prog.slotCount} ${strings.slotsCount} · ${prog.crossfadeMs} ms",
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )

                        Spacer(Modifier.height(12.dp))
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            if (!isActive) {
                                Button(onClick = { onActivate(prog.id) }) {
                                    Text(strings.activate)
                                }
                            }
                            OutlinedButton(onClick = { onEdit(prog.id) }) {
                                Icon(Icons.Default.Edit, contentDescription = null)
                                Text(" ${strings.edit}")
                            }
                            Spacer(Modifier.weight(1f))
                            IconButton(onClick = { onExportProgram(prog) }) {
                                Icon(
                                    Icons.Default.FileUpload,
                                    contentDescription = strings.exportProgram,
                                )
                            }
                            if (programs.size > 1) {
                                IconButton(onClick = { deleteTarget = prog }) {
                                    Icon(
                                        Icons.Default.Delete,
                                        contentDescription = strings.delete,
                                        tint = RoseErr,
                                    )
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    if (showCreate) {
        CreateProgramDialog(
            strings = strings,
            sources = sources,
            onDismiss = { showCreate = false },
            onConfirm = { input ->
                showCreate = false
                onCreate(input)
            },
        )
    }

    deleteTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { deleteTarget = null },
            title = { Text(strings.confirmDeleteTitle) },
            text = { Text(target.name) },
            confirmButton = {
                TextButton(onClick = {
                    deleteTarget = null
                    onDelete(target.id)
                }) {
                    Text(strings.delete, color = RoseErr)
                }
            },
            dismissButton = {
                TextButton(onClick = { deleteTarget = null }) {
                    Text(strings.cancel)
                }
            },
        )
    }
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun SourceDropdown(
    label: String,
    sources: List<Source>,
    selectedId: String,
    onSelected: (String) -> Unit,
    modifier: Modifier = Modifier,
) {
    var expanded by remember { mutableStateOf(false) }
    val selectedName = sources.firstOrNull { it.id == selectedId }?.name ?: selectedId

    ExposedDropdownMenuBox(
        expanded = expanded,
        onExpandedChange = { expanded = !expanded },
        modifier = modifier,
    ) {
        OutlinedTextField(
            value = selectedName,
            onValueChange = {},
            readOnly = true,
            label = { Text(label) },
            trailingIcon = { ExposedDropdownMenuDefaults.TrailingIcon(expanded = expanded) },
            modifier = Modifier
                .menuAnchor(MenuAnchorType.PrimaryNotEditable)
                .fillMaxWidth(),
        )
        ExposedDropdownMenu(
            expanded = expanded,
            onDismissRequest = { expanded = false },
        ) {
            sources.forEach { src ->
                DropdownMenuItem(
                    text = { Text(src.name) },
                    onClick = {
                        onSelected(src.id)
                        expanded = false
                    },
                )
            }
        }
    }
}

@Composable
private fun CreateProgramDialog(
    strings: AppStrings,
    sources: List<Source>,
    onDismiss: () -> Unit,
    onConfirm: (ProgramCreateInput) -> Unit,
) {
    var name by remember { mutableStateOf("") }
    var defId by remember { mutableStateOf(sources.firstOrNull()?.id.orEmpty()) }
    var fbId by remember { mutableStateOf(sources.getOrNull(1)?.id ?: defId) }
    var crossfade by remember { mutableStateOf("500") }

    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(strings.createProgramTitle) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                OutlinedTextField(
                    value = name,
                    onValueChange = { name = it },
                    label = { Text(strings.programName) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
                SourceDropdown(
                    label = strings.defaultSource,
                    sources = sources,
                    selectedId = defId,
                    onSelected = { defId = it },
                )
                SourceDropdown(
                    label = strings.fallbackSource,
                    sources = sources,
                    selectedId = fbId,
                    onSelected = { fbId = it },
                )
                OutlinedTextField(
                    value = crossfade,
                    onValueChange = { crossfade = it.filter(Char::isDigit) },
                    label = { Text(strings.crossfadeMs) },
                    singleLine = true,
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        },
        confirmButton = {
            Button(
                enabled = name.isNotBlank() && defId.isNotBlank() && fbId.isNotBlank(),
                onClick = {
                    val ms = crossfade.toIntOrNull()?.coerceIn(0, 10_000) ?: 500
                    onConfirm(
                        ProgramCreateInput(
                            name = name.trim(),
                            defaultSourceId = defId,
                            fallbackSourceId = fbId,
                            crossfadeMs = ms,
                        )
                    )
                },
            ) {
                Text(strings.save)
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) {
                Text(strings.cancel)
            }
        },
    )
}
