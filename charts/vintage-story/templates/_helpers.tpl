{{- /*
Every file under files/ as "ConfigMap key: path below /opt/vintage-story".
Keys can't contain "/", so nested paths use "__" (ModConfig__Watersheds__...).
*/ -}}
{{- define "vintage-story.files" -}}
{{- range $path, $_ := .Files.Glob "files/**" }}
{{- $relative := trimPrefix "files/" $path }}
{{ $relative | replace "/" "__" | quote }}: {{ $relative | quote }}
{{- end }}
{{- end }}
