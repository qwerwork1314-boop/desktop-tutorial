import Foundation

/// Validates tool arguments against the JSON Schema subset Omni uses for tool
/// input schemas: `type`, `properties`, `required`, `additionalProperties`,
/// `items`, `enum`, `const`, `minimum`/`maximum`, `exclusiveMinimum`/`exclusiveMaximum`,
/// `minLength`/`maxLength`, `pattern`, `minItems`/`maxItems`, `anyOf`, `oneOf`.
///
/// Every tool call proposed by a model is validated before it can execute.
public enum JSONSchemaValidator {
    public struct Violation: Sendable, Hashable, CustomStringConvertible {
        public var path: String
        public var message: String
        public var description: String { "\(path): \(message)" }
    }

    public static func validate(_ value: JSONValue, against schema: JSONValue) -> [Violation] {
        var violations: [Violation] = []
        check(value, schema, path: "$", into: &violations, depth: 0)
        return violations
    }

    public static func isValid(_ value: JSONValue, against schema: JSONValue) -> Bool {
        validate(value, against: schema).isEmpty
    }

    private static let maxDepth = 32

    private static func check(_ value: JSONValue, _ schema: JSONValue, path: String, into out: inout [Violation], depth: Int) {
        guard depth < maxDepth else {
            out.append(Violation(path: path, message: "nesting too deep"))
            return
        }
        // `true` accepts everything, `false` rejects everything.
        if case .bool(let accepts) = schema {
            if !accepts { out.append(Violation(path: path, message: "no value is allowed here")) }
            return
        }
        guard case .object(let s) = schema else { return }

        if let anyOf = s["anyOf"]?.arrayValue {
            let ok = anyOf.contains { validate(value, against: $0).isEmpty }
            if !ok { out.append(Violation(path: path, message: "does not match any allowed schema")) }
        }
        if let oneOf = s["oneOf"]?.arrayValue {
            let matches = oneOf.filter { validate(value, against: $0).isEmpty }.count
            if matches != 1 { out.append(Violation(path: path, message: "must match exactly one schema (matched \(matches))")) }
        }

        if let typeSpec = s["type"] {
            let allowed: [String]
            switch typeSpec {
            case .string(let t): allowed = [t]
            case .array(let ts): allowed = ts.compactMap(\.stringValue)
            default: allowed = []
            }
            if !allowed.isEmpty, !matchesType(value, allowed) {
                out.append(Violation(path: path, message: "expected \(allowed.joined(separator: " or ")), got \(value.typeName)"))
                return
            }
        }

        if let options = s["enum"]?.arrayValue, !options.contains(where: { equalJSON($0, value) }) {
            let rendered = options.map { $0.serialized() }.joined(separator: ", ")
            out.append(Violation(path: path, message: "must be one of [\(rendered)]"))
        }
        if let constant = s["const"], !equalJSON(constant, value) {
            out.append(Violation(path: path, message: "must equal \(constant.serialized())"))
        }

        switch value {
        case .number(let n):
            if let min = s["minimum"]?.doubleValue, n < min { out.append(Violation(path: path, message: "must be ≥ \(format(min))")) }
            if let max = s["maximum"]?.doubleValue, n > max { out.append(Violation(path: path, message: "must be ≤ \(format(max))")) }
            if let min = s["exclusiveMinimum"]?.doubleValue, n <= min { out.append(Violation(path: path, message: "must be > \(format(min))")) }
            if let max = s["exclusiveMaximum"]?.doubleValue, n >= max { out.append(Violation(path: path, message: "must be < \(format(max))")) }
        case .string(let str):
            let length = str.count
            if let min = s["minLength"]?.intValue, length < min { out.append(Violation(path: path, message: "must have at least \(min) characters")) }
            if let max = s["maxLength"]?.intValue, length > max { out.append(Violation(path: path, message: "must have at most \(max) characters")) }
            if let pattern = s["pattern"]?.stringValue {
                if let regex = try? NSRegularExpression(pattern: pattern) {
                    let range = NSRange(str.startIndex..<str.endIndex, in: str)
                    if regex.firstMatch(in: str, range: range) == nil {
                        out.append(Violation(path: path, message: "does not match pattern \(pattern)"))
                    }
                } else {
                    out.append(Violation(path: path, message: "schema has an invalid pattern"))
                }
            }
        case .array(let items):
            if let min = s["minItems"]?.intValue, items.count < min { out.append(Violation(path: path, message: "must have at least \(min) items")) }
            if let max = s["maxItems"]?.intValue, items.count > max { out.append(Violation(path: path, message: "must have at most \(max) items")) }
            if let itemSchema = s["items"] {
                for (index, item) in items.enumerated() {
                    check(item, itemSchema, path: "\(path)[\(index)]", into: &out, depth: depth + 1)
                }
            }
        case .object(let dict):
            let properties = s["properties"]?.objectValue ?? [:]
            for name in s["required"]?.arrayValue?.compactMap(\.stringValue) ?? [] where dict[name] == nil || dict[name]?.isNull == true && !(allowsNull(properties[name])) {
                out.append(Violation(path: "\(path).\(name)", message: "is required"))
            }
            for (key, child) in dict.sorted(by: { $0.key < $1.key }) {
                if let propSchema = properties[key] {
                    check(child, propSchema, path: "\(path).\(key)", into: &out, depth: depth + 1)
                } else if let additional = s["additionalProperties"] {
                    check(child, additional, path: "\(path).\(key)", into: &out, depth: depth + 1)
                }
            }
        default:
            break
        }
    }

    private static func allowsNull(_ schema: JSONValue?) -> Bool {
        guard let schema else { return false }
        switch schema["type"] {
        case .string(let t): return t == "null"
        case .array(let ts): return ts.contains(.string("null"))
        default: return false
        }
    }

    private static func matchesType(_ value: JSONValue, _ allowed: [String]) -> Bool {
        for type in allowed {
            switch (type, value) {
            case ("null", .null), ("boolean", .bool), ("string", .string), ("array", .array), ("object", .object), ("number", .number):
                return true
            case ("integer", .number(let n)) where n.rounded() == n:
                return true
            default:
                continue
            }
        }
        return false
    }

    /// Numeric-aware equality (1 == 1.0).
    private static func equalJSON(_ a: JSONValue, _ b: JSONValue) -> Bool {
        a == b
    }

    private static func format(_ n: Double) -> String {
        n.rounded() == n ? String(Int(n)) : String(n)
    }
}
