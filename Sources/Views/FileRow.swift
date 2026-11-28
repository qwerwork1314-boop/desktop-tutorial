import SwiftUI
import UniformTypeIdentifiers

struct FileRow: View {
    let file: ReceivedFile
    let locale: Locale

    var body: some View {
        HStack(spacing: 12) {
            Image(systemName: file.iconName)
                .font(.title3)
                .foregroundStyle(file.iconColor)
                .frame(width: 40, height: 40)
                .background(file.iconColor.opacity(0.14), in: RoundedRectangle(cornerRadius: 9, style: .continuous))
            VStack(alignment: .leading, spacing: 3) {
                Text(file.name)
                    .font(.body)
                    .lineLimit(2)
                    .truncationMode(.middle)
                HStack(spacing: 6) {
                    Text(ByteCountFormatter.string(fromByteCount: file.size, countStyle: .file))
                    Text("·")
                    Text(file.date.formatted(Date.FormatStyle(date: .abbreviated, time: .shortened, locale: locale)))
                }
                .font(.caption)
                .foregroundStyle(.secondary)
                .lineLimit(1)
            }
            Spacer(minLength: 0)
        }
        .padding(.vertical, 2)
    }
}

extension ReceivedFile {
    var iconName: String {
        guard let type = contentType else { return "doc" }
        if type.conforms(to: .image) { return "photo" }
        if type.conforms(to: .movie) { return "film" }
        if type.conforms(to: .audio) { return "music.note" }
        if type.conforms(to: .pdf) { return "doc.richtext" }
        if type.conforms(to: .archive) { return "doc.zipper" }
        if type.conforms(to: .text) || type.conforms(to: .sourceCode) { return "doc.text" }
        return "doc"
    }

    var iconColor: Color {
        guard let type = contentType else { return .gray }
        if type.conforms(to: .image) { return .blue }
        if type.conforms(to: .movie) { return .purple }
        if type.conforms(to: .audio) { return .pink }
        if type.conforms(to: .pdf) { return .red }
        if type.conforms(to: .archive) { return .orange }
        if type.conforms(to: .text) || type.conforms(to: .sourceCode) { return .teal }
        return .gray
    }
}
