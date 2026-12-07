import OmniKit
import PhotosUI
import SwiftUI

/// Typed conversation with image attachments.
struct TextSessionView: View {
    @Environment(AssistantCoordinator.self) private var coordinator
    @Environment(SettingsStore.self) private var settings
    @Environment(\.dismiss) private var dismiss
    @State private var input = ""
    @State private var pickerItems: [PhotosPickerItem] = []
    @State private var attachments: [LLMImage] = []
    @FocusState private var focused: Bool

    private var session: TextSessionController { coordinator.text }

    var body: some View {
        NavigationStack {
            ScrollViewReader { proxy in
                ScrollView {
                    LazyVStack(alignment: .leading, spacing: 12) {
                        if session.items.isEmpty {
                            emptyState
                        }
                        ForEach(session.items) { item in
                            row(item).id(item.id)
                        }
                        if !session.draft.isEmpty {
                            Text(LocalizedStringKey(session.draft))
                                .textSelection(.enabled)
                                .id("draft")
                        } else if session.isRunning {
                            HStack(spacing: 8) {
                                ProgressView()
                                Text(session.phase.title).foregroundStyle(.secondary)
                            }
                            .id("progress")
                        }
                        if let plan = session.plan, plan.steps.count > 1 {
                            PlanView(plan: plan)
                        }
                        if let request = ConfirmationCenter.shared.pending {
                            ConfirmationCard(request: request) { ConfirmationCenter.shared.resolve($0) }
                                .id(request.id)
                        }
                    }
                    .padding()
                }
                .scrollDismissesKeyboard(.interactively)
                .onChange(of: session.items.count) {
                    if let last = session.items.last { withAnimation { proxy.scrollTo(last.id, anchor: .bottom) } }
                }
                .onChange(of: session.draft) {
                    proxy.scrollTo("draft", anchor: .bottom)
                }
            }
            .safeAreaInset(edge: .bottom) { inputBar }
            .navigationTitle(session.modelName.isEmpty ? String(localized: "Chat") : session.modelName)
            .navigationBarTitleDisplayMode(.inline)
            .toolbar {
                ToolbarItem(placement: .cancellationAction) {
                    Button("Close") { coordinator.presentation = nil }
                }
                ToolbarItemGroup(placement: .primaryAction) {
                    Button {
                        session.newConversation()
                    } label: {
                        Image(systemName: "square.and.pencil")
                    }
                    .accessibilityLabel(Text("New conversation"))
                    Button {
                        Task { await coordinator.activateVoiceSession(source: .inApp) }
                    } label: {
                        Image(systemName: "waveform")
                    }
                    .accessibilityLabel(Text("Voice"))
                }
            }
            .onAppear {
                if let id = coordinator.conversationToOpen, let record = PersistenceController.shared.conversation(id: id) {
                    session.load(record)
                    coordinator.conversationToOpen = nil
                }
            }
            .onChange(of: pickerItems) { _, items in
                Task { await loadAttachments(items) }
            }
        }
    }

    private var emptyState: some View {
        VStack(spacing: 14) {
            OmniOrbGlyph(theme: settings.settings.island.theme, phase: .completed)
                .frame(width: 72, height: 72)
            Text("Ask anything, or tell Omni what to do.")
                .font(.headline)
            Text("Try “Remind me to call the dentist tomorrow at 10” or attach a screenshot and ask about it.")
                .font(.subheadline)
                .foregroundStyle(.secondary)
                .multilineTextAlignment(.center)
        }
        .frame(maxWidth: .infinity)
        .padding(.top, 60)
    }

    @ViewBuilder
    private func row(_ item: TextSessionController.Item) -> some View {
        switch item.role {
        case .user:
            VStack(alignment: .trailing, spacing: 6) {
                if !item.images.isEmpty {
                    ScrollView(.horizontal) {
                        HStack {
                            ForEach(Array(item.images.enumerated()), id: \.offset) { _, data in
                                if let image = UIImage(data: data) {
                                    Image(uiImage: image)
                                        .resizable()
                                        .scaledToFill()
                                        .frame(width: 120, height: 160)
                                        .clipShape(RoundedRectangle(cornerRadius: 12, style: .continuous))
                                }
                            }
                        }
                    }
                }
                if !item.text.isEmpty {
                    Text(item.text)
                        .padding(.horizontal, 14)
                        .padding(.vertical, 9)
                        .background(Color.accentColor.opacity(0.25), in: RoundedRectangle(cornerRadius: 18, style: .continuous))
                }
            }
            .frame(maxWidth: .infinity, alignment: .trailing)
        case .assistant:
            Text(LocalizedStringKey(item.text))
                .textSelection(.enabled)
        case .tool:
            ToolChip(title: item.text, status: item.toolStatus)
        case .notice:
            Label(item.text, systemImage: "exclamationmark.bubble")
                .font(.footnote)
                .foregroundStyle(.secondary)
        }
    }

    private var inputBar: some View {
        VStack(spacing: 8) {
            if !attachments.isEmpty {
                ScrollView(.horizontal) {
                    HStack {
                        ForEach(Array(attachments.enumerated()), id: \.offset) { index, image in
                            if let preview = UIImage(data: image.data) {
                                Image(uiImage: preview)
                                    .resizable()
                                    .scaledToFill()
                                    .frame(width: 56, height: 56)
                                    .clipShape(RoundedRectangle(cornerRadius: 10, style: .continuous))
                                    .overlay(alignment: .topTrailing) {
                                        Button {
                                            attachments.remove(at: index)
                                        } label: {
                                            Image(systemName: "xmark.circle.fill").symbolRenderingMode(.palette)
                                                .foregroundStyle(.white, .black.opacity(0.6))
                                        }
                                    }
                            }
                        }
                    }
                    .padding(.horizontal)
                }
            }
            HStack(alignment: .bottom, spacing: 10) {
                PhotosPicker(selection: $pickerItems, maxSelectionCount: 4, matching: .images) {
                    Image(systemName: "photo.on.rectangle.angled")
                        .font(.title3)
                        .frame(width: 36, height: 36)
                }
                .accessibilityLabel(Text("Attach images"))
                TextField("Message Omni", text: $input, axis: .vertical)
                    .lineLimit(1...6)
                    .focused($focused)
                    .padding(.horizontal, 14)
                    .padding(.vertical, 9)
                    .background(.thinMaterial, in: RoundedRectangle(cornerRadius: 20, style: .continuous))
                if session.isRunning {
                    Button {
                        session.cancel()
                    } label: {
                        Image(systemName: "stop.circle.fill").font(.title)
                    }
                    .accessibilityLabel(Text("Stop"))
                } else {
                    Button(action: send) {
                        Image(systemName: "arrow.up.circle.fill").font(.title)
                    }
                    .disabled(input.trimmingCharacters(in: .whitespacesAndNewlines).isEmpty && attachments.isEmpty)
                    .accessibilityLabel(Text("Send"))
                }
            }
            .padding(.horizontal)
            .padding(.vertical, 8)
        }
        .background(.bar)
    }

    private func send() {
        let text = input
        let images = attachments
        input = ""
        attachments = []
        pickerItems = []
        session.send(text, images: images)
    }

    private func loadAttachments(_ items: [PhotosPickerItem]) async {
        var loaded: [LLMImage] = []
        for item in items {
            if let data = try? await item.loadTransferable(type: Data.self), let image = ImagePreparation.prepare(data) {
                loaded.append(image)
            }
        }
        attachments = loaded
    }
}
