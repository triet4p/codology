use std::env;
use std::ffi::OsString;
use std::fs;
use std::io::{self, Write};
use std::path::{Path, PathBuf};
use std::process::ExitCode;
use std::time::{SystemTime, UNIX_EPOCH};

use codology_ir::IrDocument;
use codology_wire::{decode_str, encode_str, SeedRecord, SeedValue};
use replenishment_domain::{Product, SupplierRef, WarehouseRef, PRODUCT_IDENTITY, PRODUCT_VERSION};

struct Arguments {
    ir: PathBuf,
    payload: PathBuf,
    out: Option<PathBuf>,
}

enum Failure {
    Usage(String),
    Io(String),
    Data(String),
}

impl Failure {
    fn exit_code(&self) -> ExitCode {
        match self {
            Self::Usage(_) | Self::Io(_) => ExitCode::from(2),
            Self::Data(_) => ExitCode::from(1),
        }
    }

    fn message(&self) -> &str {
        match self {
            Self::Usage(message) | Self::Io(message) | Self::Data(message) => message,
        }
    }
}

fn main() -> ExitCode {
    match run() {
        Ok(output) => match io::stdout().write_all(output.as_bytes()) {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("error: could not write output: {error}");
                ExitCode::from(1)
            }
        },
        Err(failure) => {
            eprintln!("error: {}", failure.message());
            failure.exit_code()
        }
    }
}

fn run() -> Result<String, Failure> {
    let arguments = parse_arguments(env::args_os().skip(1))?;
    let ir_bytes = fs::read(&arguments.ir).map_err(|error| {
        Failure::Io(format!(
            "could not read IR {}: {error}",
            arguments.ir.display()
        ))
    })?;
    let document = IrDocument::load_bytes(&ir_bytes)
        .map_err(|error| Failure::Data(format!("invalid IR: {error}")))?;
    let payload_bytes = fs::read(&arguments.payload).map_err(|error| {
        Failure::Io(format!(
            "could not read payload {}: {error}",
            arguments.payload.display()
        ))
    })?;
    let payload = std::str::from_utf8(&payload_bytes)
        .map_err(|error| Failure::Data(format!("payload is not valid UTF-8: {error}")))?;
    let record = decode_str(&document, payload)
        .map_err(|error| Failure::Data(format!("invalid payload: {error}")))?;
    let product = map_product(&record).map_err(Failure::Data)?;
    let available = product
        .on_hand
        .checked_sub(product.reserved_stock)
        .ok_or_else(|| Failure::Data("available stock arithmetic overflow".to_owned()))?;
    let shortage = product
        .target_stock
        .checked_sub(available)
        .ok_or_else(|| Failure::Data("shortage arithmetic overflow".to_owned()))?
        .max(0);

    let mut lines = metadata_lines(&document).map_err(Failure::Data)?;
    lines.push(format!("product: {}", product.name));
    lines.push(format!("available: {available}"));
    lines.push(format!("shortage: {shortage}"));
    let output = format!("{}\n", lines.join("\n"));

    if let Some(path) = arguments.out {
        let encoded = encode_str(&document, &record)
            .map_err(|error| Failure::Data(format!("could not encode payload: {error}")))?;
        write_output(&path, encoded.as_bytes())?;
    }

    Ok(output)
}

fn write_output(path: &Path, bytes: &[u8]) -> Result<(), Failure> {
    let file_name = path
        .file_name()
        .ok_or_else(|| Failure::Io(format!("output path {} has no file name", path.display())))?;
    let parent = path
        .parent()
        .filter(|parent| !parent.as_os_str().is_empty())
        .unwrap_or_else(|| Path::new("."));

    for attempt in 0..16 {
        let nanos = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map_err(|error| Failure::Io(format!("could not timestamp output path: {error}")))?
            .as_nanos();
        let mut temporary_name = file_name.to_os_string();
        temporary_name.push(format!(".tmp.{}.{}.{}", std::process::id(), nanos, attempt));
        let temporary_path = parent.join(temporary_name);
        let mut file = match fs::OpenOptions::new()
            .write(true)
            .create_new(true)
            .open(&temporary_path)
        {
            Ok(file) => file,
            Err(error) if error.kind() == io::ErrorKind::AlreadyExists => continue,
            Err(error) => {
                return Err(Failure::Io(format!(
                    "could not create temporary payload for {}: {error}",
                    path.display()
                )));
            }
        };

        let write_result = file.write_all(bytes);
        drop(file);
        if let Err(error) = write_result {
            let _ = fs::remove_file(&temporary_path);
            return Err(Failure::Io(format!(
                "could not write payload {}: {error}",
                path.display()
            )));
        }
        if let Err(error) = fs::rename(&temporary_path, path) {
            let _ = fs::remove_file(&temporary_path);
            return Err(Failure::Io(format!(
                "could not replace payload {}: {error}",
                path.display()
            )));
        }
        return Ok(());
    }

    Err(Failure::Io(format!(
        "could not reserve a unique temporary payload path for {}",
        path.display()
    )))
}

fn parse_arguments(arguments: impl Iterator<Item = OsString>) -> Result<Arguments, Failure> {
    let mut arguments = arguments;
    let mut ir = None;
    let mut payload = None;
    let mut out = None;

    while let Some(argument) = arguments.next() {
        if argument == "--ir" {
            if ir.is_some() {
                return Err(usage("--ir may be provided only once"));
            }
            ir = Some(PathBuf::from(
                arguments
                    .next()
                    .ok_or_else(|| usage("--ir requires a path"))?,
            ));
        } else if argument == "--payload" {
            if payload.is_some() {
                return Err(usage("--payload may be provided only once"));
            }
            payload = Some(PathBuf::from(
                arguments
                    .next()
                    .ok_or_else(|| usage("--payload requires a path"))?,
            ));
        } else if argument == "--out" {
            if out.is_some() {
                return Err(usage("--out may be provided only once"));
            }
            out = Some(PathBuf::from(
                arguments
                    .next()
                    .ok_or_else(|| usage("--out requires a path"))?,
            ));
        } else {
            return Err(usage(format!("unexpected argument {argument:?}")));
        }
    }

    let ir = ir.ok_or_else(|| usage("missing required --ir path"))?;
    let payload = payload.ok_or_else(|| usage("missing required --payload path"))?;
    Ok(Arguments { ir, payload, out })
}

fn usage(message: impl Into<String>) -> Failure {
    Failure::Usage(format!(
        "{}\nusage: replenishment-consumer --ir PATH --payload PATH [--out PATH]",
        message.into()
    ))
}

fn metadata_lines(document: &IrDocument) -> Result<Vec<String>, String> {
    let definition = document
        .object_type(PRODUCT_IDENTITY, PRODUCT_VERSION)
        .ok_or_else(|| {
            format!("IR does not define {PRODUCT_IDENTITY}@{PRODUCT_VERSION} for metadata")
        })?;
    let mut lines = vec![
        format!("metadata: {}@{}", definition.identity, definition.version),
        format!(
            "owner: {}@{}",
            definition.owner.identity, definition.owner.version
        ),
    ];
    lines.extend(
        definition
            .fields
            .iter()
            .map(|field| format!("field {}: {}", field.name, field.logical_type)),
    );
    lines.extend(definition.links.iter().map(|link| {
        format!(
            "link {} -> {}@{} required={}",
            link.name, link.target.identity, link.target.version, link.required
        )
    }));
    Ok(lines)
}

fn map_product(record: &SeedRecord) -> Result<Product, String> {
    if record.identity != PRODUCT_IDENTITY || record.version != PRODUCT_VERSION {
        return Err(format!(
            "decoded record is {}@{}, expected {PRODUCT_IDENTITY}@{PRODUCT_VERSION}",
            record.identity, record.version
        ));
    }

    Ok(Product {
        name: required_text(&record, "name")?.to_owned(),
        on_hand: required_int(&record, "on_hand")?,
        reserved_stock: required_int(&record, "reserved_stock")?,
        target_stock: required_int(&record, "target_stock")?,
        warehouse: WarehouseRef {
            name: reference_name(&record, "warehouse")?,
        },
        supplier: SupplierRef {
            name: reference_name(&record, "supplier")?,
        },
    })
}

fn required_value<'a>(record: &'a SeedRecord, name: &str) -> Result<&'a SeedValue, String> {
    record
        .values
        .get(name)
        .ok_or_else(|| format!("mapping failed: missing decoded value {name}"))
}

fn required_text<'a>(record: &'a SeedRecord, name: &str) -> Result<&'a str, String> {
    match required_value(record, name)? {
        SeedValue::Text(value) => Ok(value),
        _ => Err(format!("mapping failed: decoded value {name} is not text")),
    }
}

fn required_int(record: &SeedRecord, name: &str) -> Result<i64, String> {
    match required_value(record, name)? {
        SeedValue::Int(value) => Ok(*value),
        _ => Err(format!(
            "mapping failed: decoded value {name} is not an integer"
        )),
    }
}

fn reference_name(record: &SeedRecord, name: &str) -> Result<String, String> {
    let SeedValue::Ref(reference) = required_value(record, name)? else {
        return Err(format!(
            "mapping failed: decoded value {name} is not a reference"
        ));
    };
    match reference.key.get("name") {
        Some(SeedValue::Text(value)) => Ok(value.clone()),
        _ => Err(format!(
            "mapping failed: decoded reference {name} has no text name key"
        )),
    }
}
