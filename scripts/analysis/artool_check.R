# Called by artool_check.py (D-ANA-3): runs ARTool's art() + anova() on each exported table and writes
# F, df, df_err and p per effect as JSON next to the job list.
#   Rscript --vanilla artool_check.R <jobs.json>
lib <- Sys.getenv("R_LIBS_USER", "~/Library/R/library")
suppressPackageStartupMessages(library(ARTool, lib.loc = c(path.expand(lib), .libPaths())))
args <- commandArgs(trailingOnly = TRUE)

# minimal JSON handling without extra packages: the job list is written by Python in a fixed shape
txt <- paste(readLines(args[1], warn = FALSE), collapse = "")
items <- regmatches(txt, gregexpr("\\{[^{}]*\\}", txt))[[1]]
field <- function(s, k) sub(paste0('.*"', k, '": *"([^"]*)".*'), "\\1", s)
facs <- function(s) {
  inner <- sub('.*"factors": *\\[([^]]*)\\].*', "\\1", s)
  gsub('[" ]', "", strsplit(inner, ",")[[1]])
}
num <- function(x) if (is.finite(x)) format(x, digits = 17) else "null"
out <- c()
for (it in items) {
  name <- field(it, "name"); file <- field(it, "file"); fs <- facs(it)
  d <- read.delim(file, colClasses = c(rep("character", length(fs)), "numeric"))
  for (f in fs) d[[f]] <- factor(d[[f]])
  m <- art(as.formula(paste("y ~", paste(fs, collapse = " * "))), data = d)
  a <- anova(m)
  effs <- c()
  for (i in seq_len(nrow(a))) {
    effs <- c(effs, sprintf('"%s": {"F": %s, "df": %d, "df_err": %d, "p": %s}', as.character(a$Term[i]),
                            num(a$F[i]), as.integer(a$Df[i]), as.integer(a$Df.res[i]), num(a$`Pr(>F)`[i])))
  }
  out <- c(out, sprintf('"%s": {%s}', name, paste(effs, collapse = ", ")))
}
ver <- sprintf('"_versions": "%s, ARTool %s"', R.version.string, as.character(packageVersion("ARTool")))
writeLines(paste0("{", paste(c(out, ver), collapse = ", "), "}"), paste0(args[1], ".out.json"))
