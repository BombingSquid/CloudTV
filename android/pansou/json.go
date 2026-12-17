package json

import (
	"bytes"
	std "encoding/json"
	"io"
)

var API standardAPI

type standardAPI struct{}
type Decoder = *std.Decoder
type Encoder = *std.Encoder
type Number = std.Number
type RawMessage = std.RawMessage

func (standardAPI) NewEncoder(w io.Writer) Encoder { return std.NewEncoder(w) }
func (standardAPI) NewDecoder(r io.Reader) Decoder {
	d := std.NewDecoder(r)
	d.UseNumber()
	return d
}

var NewEncoder = API.NewEncoder
var NewDecoder = API.NewDecoder
var Marshal = std.Marshal
var MarshalIndent = std.MarshalIndent

func Unmarshal(data []byte, v any) error {
	if !std.Valid(data) {
		return std.Unmarshal(data, v)
	}
	return NewDecoder(bytes.NewReader(data)).Decode(v)
}

func MarshalString(v any) (string, error) {
	data, err := Marshal(v)
	return string(data), err
}

func UnmarshalString(data string, v any) error {
	return Unmarshal([]byte(data), v)
}
