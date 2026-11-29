from reviewer.remediator import extract_imported_packages, restore_canonical_imports, validate_code_integrity


def test_extract_imported_packages():
    code = """
    import React from "react";
    import { motion, AnimatePresence } from "motion/react";
    import { useClinicStore } from "@/lib/store/useClinicStore";
    import fs from "fs";
    import { Button } from "./Button";
    """
    pkgs = extract_imported_packages(code, "Test.tsx")
    assert "react" in pkgs
    assert "motion/react" in pkgs
    assert pkgs["motion/react"] == "motion"
    assert "fs" not in pkgs  # Node builtin ignored
    assert "@/lib/store/useClinicStore" not in pkgs  # local alias ignored
    assert "./Button" not in pkgs  # relative ignored


def test_detect_phantom_package():
    orig = """
    import { motion } from "motion/react";
    export const Card = () => <motion.div>Hello</motion.div>;
    """
    cand = """
    import { motion } from "framer-motion";
    export const Card = () => <motion.div>Hello</motion.div>;
    """
    # Candidate imports framer-motion, but project only declared 'motion'
    valid, reason = validate_code_integrity(orig, cand, "Card.tsx", declared_dependencies={"motion", "react"})
    assert not valid
    assert "Phantom dependency detected" in reason or "framer-motion" in reason


def test_restore_canonical_imports():
    orig = """
    import React from "react";
    import { motion } from "motion/react";
    export const Box = ({ count }: { count: number }) => {
        return <motion.div>{count}</motion.div>;
    };
    """
    cand = """
    import React from "react";
    import { motion } from "framer-motion";
    export const Box = ({ count }: { count: number }) => {
        return <motion.div>{count}</motion.div>;
    };
    """
    restored = restore_canonical_imports(orig, cand, "Box.tsx")
    assert 'from "motion/react"' in restored
    assert 'from "framer-motion"' not in restored

    # Validating restored code passes
    valid, reason = validate_code_integrity(orig, restored, "Box.tsx", declared_dependencies={"motion", "react"})
    assert valid
    assert reason == "OK"


if __name__ == "__main__":
    test_extract_imported_packages()
    test_detect_phantom_package()
    test_restore_canonical_imports()
    print("ALL TESTS PASSED SUCCESSFULLY!")
