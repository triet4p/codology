use codology_ir::{
    StructuralDefinitionRef, StructuralField, StructuralFieldType, StructuralIrDocument,
};
use std::env;
use std::fs;
use std::path::PathBuf;
use std::process::ExitCode;

struct Arguments {
    ir: PathBuf,
    identity: String,
    version: String,
}

fn main() -> ExitCode {
    match run() {
        Ok(()) => ExitCode::SUCCESS,
        Err(error) => {
            eprintln!("error: {error}");
            ExitCode::from(1)
        }
    }
}

fn run() -> Result<(), String> {
    let arguments = parse_arguments(env::args_os().skip(1))?;
    let bytes = fs::read(&arguments.ir)
        .map_err(|error| format!("could not read {}: {error}", arguments.ir.display()))?;
    let document = StructuralIrDocument::load_bytes(&bytes)
        .map_err(|error| format!("invalid structural IR: {error}"))?;
    let definition = document
        .lookup(&arguments.identity, &arguments.version)
        .ok_or_else(|| {
            format!(
                "exact definition {}@{} is not present",
                arguments.identity, arguments.version
            )
        })?;
    print_definition(definition);
    Ok(())
}

fn parse_arguments(
    arguments: impl Iterator<Item = std::ffi::OsString>,
) -> Result<Arguments, String> {
    let mut arguments = arguments;
    let mut ir = None;
    let mut identity = None;
    let mut version = None;
    while let Some(argument) = arguments.next() {
        match argument.to_str() {
            Some("--ir") => set_once(&mut ir, next_path(&mut arguments, "--ir")?, "--ir")?,
            Some("--identity") => set_once(
                &mut identity,
                next_text(&mut arguments, "--identity")?,
                "--identity",
            )?,
            Some("--version") => set_once(
                &mut version,
                next_text(&mut arguments, "--version")?,
                "--version",
            )?,
            _ => return Err(format!("unexpected argument {argument:?}")),
        }
    }
    Ok(Arguments {
        ir: ir.ok_or_else(|| "missing required --ir path".to_owned())?,
        identity: identity.ok_or_else(|| "missing required --identity".to_owned())?,
        version: version.ok_or_else(|| "missing required --version".to_owned())?,
    })
}

fn next_path(
    arguments: &mut impl Iterator<Item = std::ffi::OsString>,
    option: &str,
) -> Result<PathBuf, String> {
    arguments
        .next()
        .map(PathBuf::from)
        .ok_or_else(|| format!("{option} requires a value"))
}

fn next_text(
    arguments: &mut impl Iterator<Item = std::ffi::OsString>,
    option: &str,
) -> Result<String, String> {
    arguments
        .next()
        .and_then(|value| value.into_string().ok())
        .filter(|value| !value.trim().is_empty())
        .ok_or_else(|| format!("{option} requires a non-empty text value"))
}

fn set_once<T>(slot: &mut Option<T>, value: T, option: &str) -> Result<(), String> {
    if slot.replace(value).is_some() {
        return Err(format!("{option} may be provided only once"));
    }
    Ok(())
}

fn print_definition(definition: StructuralDefinitionRef<'_>) {
    match definition {
        StructuralDefinitionRef::ObjectType(value) => {
            println!("definition ObjectType {}@{}", value.identity, value.version);
            println!("owner {}@{}", value.owner.identity, value.owner.version);
            println!("key-type {}", value.key_type.as_deref().unwrap_or("absent"));
            print_fields(&value.fields);
            for link in &value.links {
                println!(
                    "link {} target={}:{}@{} cardinality={} required={} navigable={} visibility={}",
                    link.name,
                    link.target.kind.as_str(),
                    link.target.identity,
                    link.target.version,
                    link.cardinality.as_str(),
                    link.required,
                    link.navigable,
                    link.visibility.as_str()
                );
            }
            for implementation in &value.implements {
                println!(
                    "implements {}@{}",
                    implementation.identity, implementation.version
                );
            }
        }
        StructuralDefinitionRef::Value(value) => {
            println!("definition Value {}@{}", value.identity, value.version);
            println!("owner {}@{}", value.owner.identity, value.owner.version);
            print_fields(&value.fields);
        }
        StructuralDefinitionRef::Interface(value) => {
            println!("definition Interface {}@{}", value.identity, value.version);
            println!("owner {}@{}", value.owner.identity, value.owner.version);
            print_fields(&value.fields);
        }
        StructuralDefinitionRef::Composition(value) => {
            println!(
                "definition Composition {}@{}",
                value.identity, value.version
            );
            println!("owner {}@{}", value.owner.identity, value.owner.version);
            println!(
                "contract {}@{}",
                value.contract.identity, value.contract.version
            );
            for member in &value.members {
                println!("member {}@{}", member.identity, member.version);
            }
        }
    }
}

fn print_fields(fields: &[StructuralField]) {
    for field in fields {
        println!(
            "field {} type={} required={} nullable={} unit={}",
            field.name,
            field_type_summary(&field.field_type),
            optional_bool(field.required),
            optional_bool(field.nullable),
            field.unit.as_deref().unwrap_or("absent")
        );
    }
}

fn field_type_summary(field_type: &StructuralFieldType) -> String {
    match field_type {
        StructuralFieldType::Scalar(name) => format!("scalar({})", name.as_str()),
        StructuralFieldType::ValueRef(target) => {
            format!("valueRef:{}@{}", target.identity, target.version)
        }
        StructuralFieldType::InlineValue(fields) => {
            let fields = fields
                .iter()
                .map(|field| {
                    format!(
                        "{}:{}[required={},nullable={}]",
                        field.name,
                        field_type_summary(&field.field_type),
                        optional_bool(field.required),
                        optional_bool(field.nullable)
                    )
                })
                .collect::<Vec<_>>()
                .join(",");
            format!("inlineValue{{{fields}}}")
        }
    }
}

fn optional_bool(value: Option<bool>) -> &'static str {
    match value {
        Some(true) => "true",
        Some(false) => "false",
        None => "absent",
    }
}
